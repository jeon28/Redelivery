"""FLOR (Florens) 스크래퍼 — API 직접 호출 방식 (2026-12 사이트 개편 대응).

분석 문서: FLOR/ANALYSIS.md §0
구현 계획: FLOR/PLAN_site_revamp_202612.html

구조:
  - 로그인만 브라우저(Chromium)로 수행한다 (슬라이더 + RSA 암호화 때문).
    로그인 후 localStorage 의 토큰을 세션 파일에 저장하고 브라우저는 즉시 닫는다.
  - 조회·사전검증·발급은 `official-api` 를 `Authorization: <토큰>` 헤더로 직접 호출.
    토큰이 살아 있는 동안에는 브라우저를 띄우지 않는다 (토큰 수명 약 2시간).

조회 흐름 (조회 = 실 발급 정책, 2026-05-21~):
  1. 번호 형식 / prefix 검사
  2. query-order-list  : Open 반납번호가 이미 있으면 그대로 채택 (재발급 안 함)
  3. check-units       : 신규 후보 사전 검증 (발급 없음)
  4. confirm           : 검증 통과 유닛 실 발급 → 반납번호 즉시 반환
  5. query-order-list  : 발급된 번호의 유효기간 보강

환경변수:
  FLOR_SESSION_DIR  세션 파일 디렉토리 (기본 /data)
  FLOR_DRY_RUN=1    confirm 을 건너뛴다 (점검용, 발급 없음)
"""
import asyncio
import base64
import json
import logging
import os
import random
import re
import time
import traceback
from pathlib import Path

from playwright.async_api import async_playwright

from scrapers.base import BaseScraper
from config.credentials import get_credential

logger = logging.getLogger(__name__)

LOGIN_URL = "https://www.florens.com/official-pc/login#/"
API_BASE = "https://www.florens.com/official-api/api/v0"
TOKEN_LS_KEY = "unimportanceToken_str"
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# 세션 파일(Playwright storage_state: 쿠키 + localStorage). 선사별로 분리.
FLOR_SESSION_DIR = Path(os.getenv("FLOR_SESSION_DIR", "/data"))


def _session_file_for(company: str) -> Path:
    suffix = {"장금상선": "SK", "흥아라인": "HA"}.get(company, "OTHER")
    return FLOR_SESSION_DIR / f"flor_session_{suffix}.json"


# Port → 기본 Depot (사용자 명시 depot 없을 때). 그 외 Port 는 depot 지정 필수.
PORT_DEFAULT_DEPOT: dict[str, str] = {
    "INCHON": "(KRINC04) SeungJin Enterprise Co., Ltd. (KRINC04)",
}

# Region → (Port 코드, Florens 표기 Port 명). 부산은 "PUSAN" (옛 로마자).
REGION_PORT: dict[str, tuple[str, str]] = {
    "INCHON": ("KRINC", "INCHON"),
    "BUSAN": ("KRPUS", "PUSAN"),
}

# ISO 6346: 영문 4 + 숫자 7 (구형 6자리 허용).
_CONTAINER_RE = re.compile(r"^[A-Z]{4}\d{6,7}$")
# Florens 표준 prefix. 이 외 prefix 도 드물게 존재하므로 무조건 차단하지 않고,
# 사용자가 확인(allow_other_prefix)하면 Florens 에 그대로 조회한다.
_FLOR_PREFIXES = ("DFSU", "FSCU", "FCIU", "FBLU")

# 반납번호: PPR / PPF / PPT … "PP + 영문 1자 + 숫자". 접두어 고정 금지.
_PPR_RE = re.compile(r"PP[A-Z]\d+")

_CHECK_ROUNDS = 3        # E06(고객 혼입) 재검증 포함 check-units 최대 횟수
_STATUS_CONCURRENCY = 5  # query-order-list 동시 호출 수


class _AuthError(RuntimeError):
    """API 가 401(미로그인/토큰 만료)을 반환."""


def _has_flor_prefix(c: str) -> bool:
    return c.startswith(_FLOR_PREFIXES)


def _to_mmdd(iso: str | None) -> str | None:
    """'2026-05-13' → '5/13'."""
    if not iso:
        return None
    m = re.match(r"^\d{4}-(\d{1,2})-(\d{1,2})$", iso.strip())
    return f"{int(m.group(1))}/{int(m.group(2))}" if m else None


def _depot_code(text: str | None) -> str | None:
    """'(KRINC04) SeungJin …' → 'KRINC04'. 코드가 없으면 원문."""
    if not text:
        return None
    m = re.search(r"\(([A-Z0-9]+)\)", text)
    return m.group(1) if m else text.strip() or None


def _jwt_exp(token: str) -> float | None:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return float(json.loads(base64.urlsafe_b64decode(payload)).get("exp"))
    except Exception:
        return None


class FlorScraper(BaseScraper):
    def __init__(self, company: str, lessor: str):
        super().__init__(company, lessor)
        self.cred = get_credential(company, lessor)
        # 표준 prefix 가 아닌 번호도 Florens 에 조회할지 (라우터가 요청값으로 설정).
        self.allow_other_prefix = False
        self._headless = True
        self._api = None
        self._token: str | None = None
        self._login_error: str | None = None

    # ------------------------------------------------------------------ #
    # 수명주기 — 브라우저는 로그인이 필요할 때만 띄운다
    # ------------------------------------------------------------------ #

    async def start(self, headless: bool = True):
        logger.info("FLOR scraper start [marker=api-v1]")
        self._headless = headless
        self._playwright = await async_playwright().start()

    async def close(self):
        try:
            if self._api:
                await self._api.dispose()
        except Exception:
            pass
        await super().close()

    # ------------------------------------------------------------------ #
    # 세션 / 로그인
    # ------------------------------------------------------------------ #

    def _load_token(self) -> str | None:
        sess = _session_file_for(self.company)
        if not sess.exists():
            return None
        try:
            state = json.loads(sess.read_text(encoding="utf-8"))
            for origin in state.get("origins", []):
                for item in origin.get("localStorage", []):
                    if item.get("name") == TOKEN_LS_KEY:
                        return (item.get("value") or "").strip('"') or None
        except Exception as exc:
            logger.warning("FLOR(%s): 세션 파일 읽기 실패: %s", self.company, exc)
        return None

    async def _open_api(self, token: str) -> None:
        if self._api:
            await self._api.dispose()
        self._token = token
        self._api = await self._playwright.request.new_context(
            extra_http_headers={"Authorization": token},
            user_agent=_USER_AGENT,
        )

    async def login(self) -> bool:
        """저장된 토큰이 유효하면 브라우저 없이 통과, 아니면 브라우저 로그인."""
        token = self._load_token()
        if token:
            exp = _jwt_exp(token)
            if exp is None or exp - time.time() > 300:
                await self._open_api(token)
                try:
                    await self._post("auth/user-info", {}, retry_auth=False)
                    logger.info("FLOR(%s): 저장된 토큰 유효 → 브라우저 로그인 생략", self.company)
                    return True
                except Exception as exc:
                    logger.info("FLOR(%s): 저장된 토큰 무효 → 재로그인: %s", self.company, exc)
            else:
                logger.info("FLOR(%s): 저장된 토큰 만료 임박 → 재로그인", self.company)
        return await self._browser_login()

    async def _browser_login(self) -> bool:
        """Chromium 으로 슬라이더 로그인 → 토큰 저장 → 브라우저 종료."""
        browser = await self._playwright.chromium.launch(
            headless=self._headless,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
        )
        try:
            context = await browser.new_context()
            page = await context.new_page()
            await page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=30_000)
            try:
                await page.wait_for_load_state("networkidle", timeout=20_000)
            except Exception:
                pass
            await asyncio.sleep(2.5)

            pw_el = await page.query_selector('input[type="password"]')
            user_el = None
            for inp in await page.query_selector_all("input"):
                t = await inp.get_attribute("type")
                if t in ("password", "hidden", "checkbox", "radio", "submit", "button"):
                    continue
                user_el = inp
                break
            if not pw_el or not user_el:
                self._login_error = "FLOR 로그인 실패: 입력 필드를 찾지 못함 (사이트 변경 가능성)"
                logger.error(self._login_error)
                return False

            await user_el.fill(self.cred.get("id", ""))
            await pw_el.fill(self.cred.get("pw", ""))
            await asyncio.sleep(0.5)

            if not await self._slider_drag(page):
                self._login_error = "FLOR 로그인 실패: 슬라이더를 찾지 못함 (사이트 변경 가능성)"
                logger.error(self._login_error)
                return False
            await asyncio.sleep(1.5)

            # 슬라이드만으로 넘어가지 않으면 Sign in 버튼 클릭 (활성일 때만).
            if "/login" in page.url:
                signin = page.locator("button").filter(
                    has_text=re.compile(r"sign[\s-]?in", re.IGNORECASE)
                ).first
                try:
                    if await signin.count() > 0 and await signin.is_enabled():
                        await signin.click(timeout=3_000)
                except Exception:
                    pass

            # 로그인 완료(=URL 전환) 또는 오류 문구 대기. 최대 20초. 재시도 없음(계정 잠금 방지).
            for _ in range(40):
                if "/login" not in page.url:
                    break
                try:
                    err = await page.evaluate(
                        r"""() => {
                            const m = (document.body.innerText || '')
                                .match(/Incorrect account or password\.?|account[^\n]{0,40}locked[^\n]{0,40}/i);
                            return m ? m[0] : null;
                        }"""
                    )
                except Exception:
                    # 로그인 성공으로 페이지가 전환되는 순간이면 evaluate 가 실패한다 → 다음 루프에서 URL 확인.
                    err = None
                if err:
                    self._login_error = f"FLOR 로그인 실패: {err} (자격증명 확인 필요)"
                    logger.error(self._login_error)
                    return False
                await asyncio.sleep(0.5)
            else:
                self._login_error = "FLOR 로그인 실패: 로그인 화면에서 넘어가지 않음"
                logger.error("%s (%s)", self._login_error, page.url)
                return False

            try:
                await page.wait_for_function(
                    "(k) => !!localStorage.getItem(k)", arg=TOKEN_LS_KEY, timeout=10_000
                )
            except Exception:
                pass
            token = await page.evaluate("(k) => localStorage.getItem(k)", TOKEN_LS_KEY)
            token = (token or "").strip('"')
            if not token:
                self._login_error = "FLOR 로그인 실패: 토큰을 찾지 못함 (사이트 변경 가능성)"
                logger.error(self._login_error)
                return False

            sess = _session_file_for(self.company)
            try:
                sess.parent.mkdir(parents=True, exist_ok=True)
                await context.storage_state(path=str(sess))
                logger.info("FLOR(%s): 로그인 OK, 세션 저장 %s", self.company, sess)
            except Exception as exc:
                logger.warning("FLOR(%s): 세션 저장 실패(이번 요청은 계속): %s", self.company, exc)

            await self._open_api(token)
            return True
        except Exception as exc:
            self._login_error = f"FLOR 로그인 오류: {str(exc).splitlines()[0] if str(exc) else exc}"
            logger.error("FLOR login exception: %s", exc)
            return False
        finally:
            await browser.close()

    @staticmethod
    async def _slider_drag(page) -> bool:
        """슬라이더 좌→우 드래그. 30 step ease-out + Y noise."""
        rects = await page.evaluate("""() => {
            const btn = document.querySelector('.slider-button');
            const track = document.querySelector('.slider-track') || document.querySelector('.slider-container');
            const br = btn && btn.getBoundingClientRect();
            const tr = track && track.getBoundingClientRect();
            return {
                btn: br ? { x: br.x, y: br.y, w: br.width, h: br.height } : null,
                track: tr ? { x: tr.x, y: tr.y, w: tr.width, h: tr.height } : null,
            };
        }""")
        if not rects.get("btn") or not rects.get("track"):
            return False
        br, tr = rects["btn"], rects["track"]
        sx = br["x"] + br["w"] / 2
        sy = br["y"] + br["h"] / 2
        ex = tr["x"] + tr["w"] - br["w"] / 2
        await page.mouse.move(sx, sy)
        await page.mouse.down()
        for i in range(1, 31):
            eased = 1 - (1 - i / 30) ** 2
            await page.mouse.move(sx + (ex - sx) * eased, sy + random.uniform(-1.5, 1.5))
            await asyncio.sleep(0.03)
        await page.mouse.up()
        return True

    # ------------------------------------------------------------------ #
    # API 호출 계층 (Florens 가 비브라우저 클라이언트를 막으면 여기만 교체)
    # ------------------------------------------------------------------ #

    async def _post(self, path: str, data: dict, retry_auth: bool = True) -> dict:
        """POST {API_BASE}/{path}. 성공 시 응답 JSON 전체(dict) 반환.

        401 이면 1회 재로그인 후 재시도 (retry_auth=False 면 하지 않음 —
        confirm 처럼 중복 실행되면 안 되는 호출용).
        """
        resp = await self._api.post(f"{API_BASE}/{path}", data=data, timeout=30_000)
        text = await resp.text()
        if resp.status == 401:
            if retry_auth:
                logger.info("FLOR %s → 401, 재로그인 후 1회 재시도", path)
                if await self._browser_login():
                    return await self._post(path, data, retry_auth=False)
            raise _AuthError(f"{path}: 인증 실패(401)")
        try:
            body = json.loads(text)
        except Exception:
            raise RuntimeError(f"{path}: 응답 해석 실패 (HTTP {resp.status}) {text[:200]}")
        if resp.status != 200 or not body.get("success") or body.get("code") != 0:
            raise RuntimeError(
                f"{path}: HTTP {resp.status} code={body.get('code')} msg={body.get('msg') or text[:200]}"
            )
        return body

    async def _order_rows(self, *, unit: str = "", order_ref: str = "") -> list[dict]:
        body = await self._post(
            "redelivery/query-order-list",
            {"orderRef": order_ref, "unitId": unit, "currentPage": 1, "pageSize": 100},
        )
        return (body.get("data") or {}).get("list") or []

    # ------------------------------------------------------------------ #
    # 결과 행 헬퍼
    # ------------------------------------------------------------------ #

    @staticmethod
    def _error_row(container: str, reason: str) -> dict:
        return {
            "container_no": container,
            "available": False,
            "status": "unavailable",
            "completed_date": None,
            "depot": None,
            "booking_ref": None,
            "over_caps": None,
            "close_date": None,
            "reason": reason,
        }

    @staticmethod
    def _number_error_row(container: str, reason: str) -> dict:
        return {
            "container_no": container,
            "available": False,
            "status": "number_error",
            "completed_date": None,
            "depot": None,
            "booking_ref": None,
            "over_caps": None,
            "close_date": None,
            "reason": reason,
        }

    @staticmethod
    def _status_kind(row: dict) -> str:
        s = (row.get("orderStatus") or "").lower()
        if "open" in s:
            return "open"
        if "close" in s:
            return "closed"
        if "void" in s or "cancel" in s:
            return "void"
        return "other"

    @classmethod
    def _pick_row(cls, rows: list[dict], kind: str) -> dict | None:
        """해당 상태의 행 중 Order Date 가 가장 최근인 것."""
        matched = [r for r in rows if cls._status_kind(r) == kind]
        if not matched:
            return None
        return max(matched, key=lambda r: r.get("orderDate") or "")

    @staticmethod
    def _open_row_result(container: str, row: dict) -> dict:
        expiry = row.get("expiryDate")
        return {
            "container_no": container,
            "available": True,
            "status": "available",
            "completed_date": None,
            "depot": _depot_code(row.get("depotName")),
            "booking_ref": row.get("orderRef") or None,
            "over_caps": None,
            # 유효기간 칸은 만료일 전용 (Order Date 매핑 금지).
            "close_date": f"EXPIRY DATE {expiry}" if expiry else None,
            "reason": None,
        }

    # ------------------------------------------------------------------ #
    # 조회 (= 실 발급)
    # ------------------------------------------------------------------ #

    async def query(
        self,
        containers: list[str],
        region: str,
        depot: str | None = None,
    ) -> list[dict]:
        results: dict[str, dict] = {}
        targets: list[str] = []   # Florens 에 실제로 조회할 번호 (입력 순서, 중복 제거)
        for c in containers:
            k = (c or "").strip().upper()
            if not k or k in results:
                continue
            if not _CONTAINER_RE.match(k):
                results[k] = self._number_error_row(k, "번호 형식 오류 (영문 4자 + 숫자 7자)")
            elif not _has_flor_prefix(k) and not self.allow_other_prefix:
                results[k] = self._number_error_row(
                    k,
                    "Florens 표준 prefix(DFSU/FSCU/FCIU/FBLU) 아님 — 조회 시 확인 창에서 "
                    "[확인]을 누르면 그대로 진행",
                )
            else:
                results[k] = self._error_row(k, "조회 실패")
                targets.append(k)
        other_prefix = [c for c in targets if not _has_flor_prefix(c)]
        if other_prefix:
            logger.info("FLOR 표준 외 prefix 진행(사용자 확인): %s", other_prefix)

        try:
            # ① 이미 Open 반납번호가 있는 유닛은 그대로 채택 (재발급 방지 1차).
            candidates = await self._adopt_open_orders(targets, results)

            # ② ~ ④ 신규 후보: 사전 검증 → 발급 → 유효기간 보강.
            if candidates:
                port_cd, port_name, depot_cd, depot_name = self._resolve_location(region, depot)
                issued = await self._check_and_confirm(
                    candidates, results, port_cd, port_name, depot_cd, depot_name
                )
                await self._fill_expiry(issued, results)
        except Exception as exc:
            logger.error("FLOR query error: %s\n%s", exc, traceback.format_exc())
            msg = str(exc).splitlines()[0] if str(exc) else "알 수 없는 오류"
            for c in targets:
                if results[c].get("reason") == "조회 실패":
                    results[c]["reason"] = f"조회 실패: {msg}"

        return [
            results.get((c or "").strip().upper()) or self._error_row(c, "결과 없음")
            for c in containers
        ]

    async def _adopt_open_orders(self, units: list[str], results: dict) -> list[str]:
        """유닛별 반납 이력 조회. Open 행이 있으면 결과로 채택, 없으면 신규 후보로 반환.

        Closed(과거 반납 이력)는 재임대 후 다시 반납할 수 있으므로 후보로 넘겨
        check-units 가 현재 가용 여부를 판정하게 한다.
        """
        sem = asyncio.Semaphore(_STATUS_CONCURRENCY)

        async def one(unit: str):
            async with sem:
                try:
                    return unit, await self._order_rows(unit=unit)
                except _AuthError:
                    raise
                except Exception as exc:
                    logger.warning("FLOR %s 이력 조회 실패 — 신규 후보로: %s", unit, exc)
                    return unit, []

        candidates: list[str] = []
        for unit, rows in await asyncio.gather(*(one(u) for u in units)):
            open_row = self._pick_row(rows, "open")
            if open_row:
                results[unit] = self._open_row_result(unit, open_row)
                logger.info("FLOR %s: 기존 Open 번호 채택 %s", unit, open_row.get("orderRef"))
            else:
                candidates.append(unit)
        return candidates

    def _resolve_location(self, region: str, depot_param: str | None) -> tuple[str, str, str, str]:
        """(portCd, portName, depotCd, depotName). depot 은 사용자 지정 우선."""
        key = (region or "").upper()
        port = REGION_PORT.get(key)
        if not port:
            raise RuntimeError(f"지원하지 않는 region: {region}")
        depot_str = (depot_param or "").strip() or PORT_DEFAULT_DEPOT.get(key)
        if not depot_str:
            raise RuntimeError(f"{region}: 기본 반납CY 미설정 — 반납CY 를 선택하세요")
        m = re.search(r"\(([A-Z0-9]+)\)", depot_str)
        if not m:
            raise RuntimeError(f"반납CY 문자열에 (코드) 가 없음: {depot_str}")
        depot_cd = m.group(1)
        # "(KRINC04) NAME (KRINC04)" → "(KRINC04) NAME"  (사이트 표기와 동일하게)
        depot_name = re.sub(r"\s*\(" + re.escape(depot_cd) + r"\)\s*$", "", depot_str).strip()
        return port[0], port[1], depot_cd, depot_name

    async def _check_and_confirm(
        self,
        candidates: list[str],
        results: dict,
        port_cd: str,
        port_name: str,
        depot_cd: str,
        depot_name: str,
    ) -> dict[str, list[str]]:
        """사전 검증(check-units) → 통과 유닛 발급(confirm). {반납번호: [유닛…]} 반환.

        한 요청에 고객(custId)이 다른 유닛이 섞이면 Florens 가 나머지를 E06 으로
        밀어내므로, E06 유닛만 모아 다시 검증한다 (최대 _CHECK_ROUNDS 회).
        """
        dry_run = os.getenv("FLOR_DRY_RUN") == "1"
        issued: dict[str, list[str]] = {}
        pending = list(candidates)

        for round_no in range(1, _CHECK_ROUNDS + 1):
            body = await self._post(
                "redelivery/check-units",
                {
                    "depotCd": depot_cd, "portCd": port_cd,
                    "portName": port_name, "depotName": depot_name,
                    "units": pending,
                },
            )
            data = body.get("data") or {}
            request_id = body.get("requestId")
            success = data.get("successUnits") or []
            fails = data.get("failUnits") or []
            contracts = {
                (c.get("leaseContractNum"), c.get("equip")): c
                for c in (data.get("contracts") or [])
            }
            logger.info(
                "FLOR check-units #%d: custId=%s 성공=%d 실패=%d (depot=%s)",
                round_no, data.get("custId"), len(success), len(fails), depot_cd,
            )

            retry: list[str] = []
            for f in fails:
                unit = (f.get("unitId") or "").upper()
                if unit not in results:
                    continue
                code = f.get("msgCode") or ""
                info = f.get("info") or "거부 (사유 미상)"
                logger.info("FLOR %s: 거부 %s %s", unit, code, info[:160])
                if code == "E06" and round_no < _CHECK_ROUNDS:
                    retry.append(unit)
                    continue
                results[unit] = self._classify_fail(unit, code, info)

            ok_units = [(s.get("unitId") or "").upper() for s in success]
            if ok_units:
                # 발급 전 최종 확인: 검증 통과 목록이 이번에 보낸 유닛의 부분집합이어야 한다.
                if not set(ok_units) <= set(pending):
                    raise RuntimeError(f"check-units 응답 유닛 불일치: {ok_units}")
                caps = self._remaining_caps(success, contracts)
                if dry_run:
                    for unit in ok_units:
                        cap = caps.get(unit) or {}
                        results[unit] = {
                            **self._error_row(unit, ""),
                            "available": True, "status": "available",
                            "depot": depot_cd, "over_caps": cap.get("label"),
                            "reason": "발급 가능 (점검 모드 — 미발급)"
                                      + (f" · {cap['text']}" if cap.get("text") else ""),
                        }
                else:
                    for ref, units in (
                        await self._confirm(request_id, ok_units, results, depot_cd, caps)
                    ).items():
                        issued.setdefault(ref, []).extend(units)

            # 진전이 없으면(재검증 대상이 그대로면) 중단.
            if not retry or set(retry) == set(pending):
                for unit in retry:
                    results[unit] = self._error_row(
                        unit, "다른 고객 유닛과 함께 검증되어 거부됨 — 단독으로 다시 조회하세요"
                    )
                break
            pending = retry

        return issued

    @staticmethod
    def _remaining_caps(success: list[dict], contracts: dict) -> dict[str, dict]:
        """유닛별 '발급 후 남는 CAP' = check-units 의 계약별 openCap 그대로.

        Florens 의 openRedlvryCap / openCap 은 이번 신청분(unitQty)을 이미 포함한
        값이다 (실측 2026-12-01: cap 3 / openRedlvryCap 3 / openCap 0 인데 검증 통과).
        따라서 추가로 빼지 않는다.
        """
        out: dict[str, dict] = {}
        for s in success:
            unit = (s.get("unitId") or "").upper()
            contract = s.get("leaseContractNum")
            c = contracts.get((contract, s.get("equip")))
            if not c:
                continue
            try:
                remaining = int(c.get("openCap"))
                cap = int(c.get("cap"))
            except (TypeError, ValueError):
                continue
            out[unit] = {
                "remaining": remaining,
                "label": f"{remaining}/{cap}",   # Over Caps 칸 표기: 잔여/전체
                "text": f"잔여 CAP {remaining}/{cap} ({contract})",
            }
        return out

    async def _confirm(
        self,
        request_id: str | None,
        units: list[str],
        results: dict,
        depot_cd: str,
        caps: dict[str, dict],
    ) -> dict[str, list[str]]:
        """confirm 호출(실 발급). 중복 발급 방지를 위해 자동 재시도하지 않는다."""
        if not request_id:
            raise RuntimeError("check-units 응답에 requestId 없음 — 발급 중단")
        logger.info("FLOR confirm 호출 (대상 %d units: %s)", len(units), units)
        try:
            body = await self._post(
                "redelivery/confirm", {"requestId": request_id}, retry_auth=False
            )
        except Exception as exc:
            # 요청이 서버에 닿았는지 알 수 없다 → 재시도 대신 실제 발급 여부를 조회로 확인.
            logger.error("FLOR confirm 실패: %s — 발급 여부 재확인", exc)
            leftover = await self._adopt_open_orders(units, results)
            for unit in leftover:
                results[unit] = self._error_row(
                    unit, "발급 요청 실패 — Florens Status 에서 확인 후 다시 조회하세요"
                )
            return {}

        issued: dict[str, list[str]] = {}
        for order in body.get("data") or []:
            ref = order.get("orderRef")
            for u in order.get("unitList") or []:
                unit = (u.get("unitId") or "").upper()
                if unit not in results or not ref:
                    continue
                cap = caps.get(unit) or {}
                results[unit] = {
                    "container_no": unit,
                    "available": True,
                    "status": "available",
                    "completed_date": None,
                    "depot": order.get("depotCd") or depot_cd,
                    "booking_ref": ref,
                    "over_caps": cap.get("label"),
                    "close_date": None,     # _fill_expiry 에서 채움
                    "reason": cap.get("text"),
                }
                issued.setdefault(ref, []).append(unit)
                logger.info("FLOR %s: 신규 발급 → %s", unit, ref)

        missing = [u for u in units if not results[u].get("booking_ref")]
        if missing:
            logger.warning("FLOR confirm 응답에 없는 유닛: %s — 이력 재확인", missing)
            for unit in await self._adopt_open_orders(missing, results):
                results[unit] = self._error_row(
                    unit, "반납번호 미확인 — Florens Status 에서 확인하세요"
                )
        return issued

    async def _fill_expiry(self, issued: dict[str, list[str]], results: dict) -> None:
        """발급된 반납번호의 유효기간(Expiry Date) 보강. 실패해도 발급 결과는 유지."""
        for ref, units in issued.items():
            try:
                rows = await self._order_rows(order_ref=ref)
            except Exception as exc:
                logger.warning("FLOR %s 유효기간 조회 실패(무시): %s", ref, exc)
                continue
            expiry = next((r.get("expiryDate") for r in rows if r.get("expiryDate")), None)
            if expiry:
                for unit in units:
                    results[unit]["close_date"] = f"EXPIRY DATE {expiry}"

    def _classify_fail(self, unit: str, code: str, info: str) -> dict:
        """check-units failUnits 항목 → 결과 행 (msgCode 표: ANALYSIS.md §0-4)."""
        # E11: 이미 Open 반납번호 있음 (재발급 방지 2차 — 사이트 자체 차단).
        if code == "E11" or "already precleared" in info.lower():
            ref = _PPR_RE.search(info)
            depot = re.search(r"Depot Code:\s*([A-Z0-9]+)", info)
            return {
                "container_no": unit,
                "available": True,
                "status": "available",
                "completed_date": None,
                "depot": depot.group(1) if depot else None,
                "booking_ref": ref.group(0) if ref else None,
                "over_caps": None,
                "close_date": None,
                "reason": info,   # 'precleared' 문구 유지 → 프론트가 '🟢 완료' 로 표시
            }
        # E02: Florens 에 없는 번호.
        if code == "E02":
            return self._number_error_row(unit, f"Florens 에 없는 번호 ({info})")
        # E14 등: 사유 원문 그대로.
        return self._error_row(unit, info)

    # ------------------------------------------------------------------ #
    # Status 단독 조회 (결과표의 [선택 항목 Status 조회])
    # ------------------------------------------------------------------ #

    async def status_detail(self, containers: list[str]) -> list[dict]:
        out: list[dict] = []
        seen: set[str] = set()
        for c in containers:
            unit = (c or "").strip().upper()
            if not unit or unit in seen:
                continue
            seen.add(unit)
            try:
                out.append(await self._status_one(unit))
            except Exception as exc:
                logger.warning("FLOR status_detail %s 실패: %s", unit, exc)
                msg = str(exc).splitlines()[0] if str(exc) else exc
                out.append(self._error_row(unit, f"Status 조회 실패: {msg}"))
        return out

    async def _status_one(self, unit: str) -> dict:
        rows = await self._order_rows(unit=unit)
        if not rows:
            return self._error_row(unit, "발급된 반납번호 없음 (신청 필요)")

        open_row = self._pick_row(rows, "open")
        if open_row:
            return self._open_row_result(unit, open_row)

        row = self._pick_row(rows, "closed") or self._pick_row(rows, "other")
        if not row:
            # 전부 Void → 이전 예약이 취소된 상태, 다시 신청 가능.
            return {
                **self._error_row(unit, "재신청 가능 (이전 예약 모두 VOID)"),
                "available": True, "status": "available",
            }

        result = {
            **self._error_row(unit, f"발급 상태: {row.get('orderStatus') or '미상'}"),
            "depot": _depot_code(row.get("depotName")),
            "booking_ref": row.get("orderRef") or None,
            "close_date": row.get("expiryDate") or None,
        }
        if self._status_kind(row) == "closed":
            off_hire = await self._off_hire_date(row, unit)
            result["reason"] = f"OFF HIRE DATE {off_hire}" if off_hire else "이미 반납됨 (Closed)"
        return result

    async def _off_hire_date(self, row: dict, unit: str) -> str | None:
        try:
            body = await self._post(
                "redelivery/query-order-detail",
                {
                    "orderRef": row.get("orderRef"),
                    "contractNum": row.get("contractNum"),
                    "equip": row.get("equip"),
                },
            )
        except Exception as exc:
            logger.info("FLOR %s 상세 조회 실패(무시): %s", unit, exc)
            return None
        for u in (body.get("data") or {}).get("unitList") or []:
            if (u.get("unitId") or "").upper() == unit:
                return u.get("ofhDate") or None
        return None
