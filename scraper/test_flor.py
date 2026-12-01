"""FLOR 점검 스크립트 — 발급 없음.

FLOR_DRY_RUN=1 을 강제하므로 confirm(실 발급)은 호출되지 않는다.
Open 번호 채택 / 사전 검증(check-units) / 거부 분류 / Status 조회까지만 확인한다.

사용:
  cd scraper
  python test_flor.py HA DFSU7713645 FCIU7011645
  python test_flor.py HA --other-prefix TEMU1234567      # 표준 외 prefix 도 조회
  python test_flor.py SK --region BUSAN --depot "(KRPUS07) YoungJin CY" DFSU0000000

로컬에서는 세션·자격증명 경로를 환경변수로 지정할 수 있다:
  FLOR_SESSION_DIR   세션 파일 디렉토리 (기본 /data)
  CREDENTIALS_FILE   자격증명 파일 (없으면 .env 사용)
"""
import argparse
import asyncio
import logging
import os
import sys
import time

os.environ["FLOR_DRY_RUN"] = "1"   # 반드시 scrapers import 전에 — 발급 차단

from scrapers.flor import FlorScraper  # noqa: E402

COMPANY = {"SK": "장금상선", "HA": "흥아라인"}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("company", choices=COMPANY)
    ap.add_argument("containers", nargs="+")
    ap.add_argument("--region", default="INCHON")
    ap.add_argument("--depot", default=None)
    ap.add_argument("--other-prefix", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    def show(title: str, rows: list[dict], elapsed: float) -> None:
        print(f"\n== {title} ({elapsed:.1f}s) ==")
        for r in rows:
            print(
                f"{r['container_no']:<12} {r.get('status') or '-':<12} "
                f"ref={r.get('booking_ref') or '-':<9} depot={r.get('depot') or '-':<8} "
                f"cap={r.get('over_caps') if r.get('over_caps') is not None else '-':<3} "
                f"exp={r.get('close_date') or '-'} | {r.get('reason') or '-'}"
            )

    s = FlorScraper(COMPANY[args.company], "FLOR")
    s.allow_other_prefix = args.other_prefix
    t0 = time.time()
    show("query (점검 모드 — 미발급)", await s.run(args.containers, args.region, depot=args.depot), time.time() - t0)

    s = FlorScraper(COMPANY[args.company], "FLOR")
    t0 = time.time()
    show("status_detail", await s.run_status_detail(args.containers), time.time() - t0)


if __name__ == "__main__":
    asyncio.run(main())
