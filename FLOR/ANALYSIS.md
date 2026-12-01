# FLOR (Florens) 사이트 분석

> 분석일: 2026-05-14
> 분석 방식: Playwright 직접 조사
> 상태: 1차 분석 — 신규 신청 폼 세부와 발급 흐름은 추가 검증 필요
>
> ⚠️ **2026-12-01 사이트 전면 개편 확인.** 아래 §0 이 현행 구조이며, §1 이후(Element UI 기준)는 **개편 전 기록**이다. 값 형식(반납번호·Port/Depot 코드·Contract)은 여전히 유효하나 DOM·URL·흐름은 §0 을 따른다.

---

## 0. 2026-12-01 개편 후 현행 구조 (실 발급 검증 완료)

> 검증: HA / `DFSU7713645`, `FCIU7011645` / INCHON / KRINC04 → **`PPT07196`** 발급 (Open). Playwright 직접 조사.

### 0-1. 한눈에 보는 변경점

| 항목 | 개편 전 | 개편 후 |
|------|--------|--------|
| Redelivery URL | `/func/redelivery#/` | **`/official-pc/redelivery#/`** (옛 URL 은 여기로 리다이렉트) |
| UI 프레임워크 | Element UI (`el-*`) | **Ant Design Vue (`ant-*`)** — 기존 셀렉터 전부 무효 |
| 백엔드 | `/func/redelivery/order/list` (GET, 쿠키) | **`/official-api/api/v0/redelivery/*` (POST JSON, Authorization 헤더)** |
| Step 2 | textarea → Next | textarea → **`Add to list`** → Next (최대 300대, 구분자 `,` `;` 공백 줄바꿈) |
| Step 3 | 거부/유효 행 혼합 테이블 | **`Successful(n)` / `Failed(n)` 탭** + 계약별 CAP 카드 |
| Confirm 결과 | 번호 미노출, 수 분 뒤 Status 반영 | **즉시 번호 표시** (`Preclear Order / Depot Code / Unit List` 표) + Status 탭 즉시 조회됨 |
| Status 검색 | Search By 라디오 (Redelivery No. / Unit No. / Advanced) | 라디오 없음. **Redelivery No. · Unit No. · Status · Port · Order Date 필드가 한 줄에 나란히** |
| Status 상세 | `+` 행 펼침 | **`View` 링크 → 모달** (Unit 목록 + `Void Order` 버튼) |
| Customer ID | 라디오 (HA 는 1개라 숨김) | **태그(`span.ctag`) 2개 표시: `HALINE`, `HEUNG`** — 선택 위젯 아님, 조작 불필요 |

### 0-2. 로그인

- URL 동일: `/official-pc/login#/`. ID/PW 입력 + 슬라이더 드래그(`.slider-button`/`.slider-track`, 기존 로직 그대로 통과). 문구가 **"Slide to Sign in"** 으로 바뀜.
- XHR: `GET /official-api/api/v0/public/rsa-pub-key` → `POST /auth/login` (비밀번호 RSA 암호화) → `POST /auth/user-info`. 로그인 후 `/user/home`.
- 비밀번호 오류 시 폼 아래 `Incorrect account or password.` 표시 (URL 은 `/login` 유지).
- **인증 토큰**: `localStorage['unimportanceToken_str']` (408자) 를 API 요청의 `Authorization` 헤더로 전송. 쿠키만으로 API 호출 시 `401 用户未登录` (실측). `session` 쿠키 만료는 로그인 후 약 2시간.
- Playwright `storage_state` 는 localStorage 를 포함하므로 기존 세션 복원 방식 유지 가능.

### 0-3. Apply Redelivery 위저드 (Ant Design)

| 단계 | 조작 | 셀렉터/비고 |
|------|------|-----------|
| Step 1 | Port, Depot 선택 → Next | `.ant-select` 0번=Port, 1번=Depot. `.ant-select-selector` 클릭 → 검색어 타이핑(`INCHON`, `KRINC04`) → `.ant-select-item-option` 클릭. **옵션은 가상 스크롤**이라 타이핑 필터 필수. Next 는 둘 다 선택 전 disabled |
| Step 2 | 번호 입력 → `Add to list` → Next | `textarea.ant-input.ta`. Add 후 "Total N results" 목록 표시, 그 전엔 Next disabled |
| Step 3 | 검증 결과 확인 → `Confirm Redelivery Order` | `Successful(n)` / `Failed(n)`. 성공표 컬럼: `Unit No. / Lease Contract / Equip. Type / Action(Remove)`. 버튼: `Prev`, `Download Excel`, `Confirm Redelivery Order` |
| 완료 | — | "Your redelivery order has been submitted successfully." + 표 `Preclear Order / Depot Code / Unit List`, 버튼 `Create a New Apply`. 확인 모달 없음 |

- 스텝 표시는 `.ant-steps-item-container` (제목 `Step 1: Select Depot` / `Step 2: Enter Unit Numbers` / `Step 3: Completed`).
- 탭은 `.tab-item` (`Apply Redelivery` / `Redelivery Status`), 활성은 `.tab-item.active`.
- 인천 Depot 옵션(HA): `KRINC04 SeungJin`, `KRINC06 Dong Ju World Container`, `KRINC08 The Logis New Port CY`.

### 0-4. API (모두 `POST https://www.florens.com/official-api/api/v0/redelivery/...`, JSON, 응답 `{code:0, success:true, data, msg}`)

| 엔드포인트 | 요청 | 응답 `data` 요지 | 발급 여부 |
|-----------|------|-----------------|---------|
| `port/options` | — | Port 목록 | 조회 |
| `depot/options` | `{portCd, currentPage, pageSize}` | `list[{depotCd, name, portCd}]` | 조회 |
| `unit-valid-format` | `{depotCd, portCd, units[]}` | `[{unitId, formatUnitId, success, msg}]` (Add to list 시) | 조회 |
| `check-units` | `{depotCd, portCd, portName, depotName, units[]}` | `custId, contracts[{leaseContractNum, equip, cap, openRedlvryCap, openCap, ...}], successUnits[{unitId, leaseContractNum, equip, info}], failUnits[]` + 최상위 **`requestId`** (Step 2 → 3 Next 시) | 조회 (사전 검증) |
| **`confirm`** | **`{requestId}`** | `[{orderRef, orderStatus:"O", depotCd, unitList[{unitId, contractNum}]}]` | **⚠ 실 발급** |
| `query-order-list` | `{orderRef, unitId, currentPage, pageSize}` | `list[{orderRef, orderStatus, contractNum, orderDate, equip, orderQty, moveQty, balQty, expiryDate, depotName, portCd, ...}]` | 조회 |
| `query-order-detail` | `{orderRef, contractNum, equip}` | `{orderRef, allowToVoid, unitList[{unitId, equip, moveDate, ofhDate, isAllowDelete}]}` | 조회 |

- `confirm` 은 `check-units` 가 준 `requestId` 만 받는다 (Step 3 "5분 내 제출" 제약의 실체로 추정).
- **브라우저 없이 직접 호출 가능 (실측)**: `Authorization: <토큰>` 헤더만 있으면 쿠키 없이도 200. 토큰은 JWT(접두어 `Bearer` 없음), `exp` 는 발급 후 약 2시간. 건당 응답 약 0.3초.
- `check-units` 의 `portName` / `depotName` 은 생략해도 동작.
- `port/options` 는 `{currentPage, pageSize}` 로 페이지 조회 (HA 167개, 한국은 `KRINC` INCHON / `KRPUS` PUSAN / `KRSEL` SEOUL).
- **`failUnits` 항목**: `{unitId, leaseContractNum, equip, msgCode, info}`. 확인된 코드:

| msgCode | info (원문) | 의미 |
|---------|------------|------|
| `E02` | `The container does not exist.` | 없는 번호 (`unit-valid-format` 도 같은 문구. 형식 오류는 `The container number is incorrect in terms of length or format.`) |
| `E06` | `The unit is on-hired by <CUST>. Please apply Redelivery of this unit in separate preclear.` | **한 요청에 고객(custId)이 다른 유닛이 섞임.** 요청의 custId 는 유닛에서 자동 결정되며, 다른 고객 유닛은 E06 으로 밀려남 → 해당 유닛만 따로 재검증 필요 |
| `E11` | `Unit has been already precleared ( Redelivery number: PPT07196, Order Date: 2026-12-01, Depot Code: KRINC04 )` | 이미 Open 반납번호 있음 (중복 발급 차단) |
| `E14` | `The equipment type cannot be precleared at the chosen location according to the terms of the contract. ...` | 계약상 해당 장소 반납 불가 |

- 관찰: 과거 HA 반납 이력이 있는 `DFSU7591613` 은 현재 타 고객 계약(`ML-EMIRATE-11`)으로 조회됨 → **Closed 이력만으로 "우리 컨테이너" 라고 단정 불가**, 현재 가용 여부는 `check-units` 로만 판정.
- **`query-order-list` 가 `expiryDate`, `depotName` 을 바로 반환** → 유효기간·Depot 확인에 상세 펼침이 필요 없음. 상세(`query-order-detail`)는 Off Hire Date(`ofhDate`) 가 필요할 때만.

### 0-5. 실 발급 결과 (2026-12-01)

| 항목 | 값 |
|------|-----|
| 반납번호 | `PPT07196` — **서로 다른 계약의 2대가 번호 1개로 묶임** |
| Depot | `KRINC04` |
| DFSU7713645 | Contract `DF-HNGA20010`, D4H, CAP 8 / Open CAP 6 |
| FCIU7011645 | Contract `LT-HEUNG-12`, D4H, CAP 3 / Open CAP 1 |
| Status 탭 | 발급 직후 `PPT07196 / Open / 2026-12-01 / Order 1 · MOV 0 · BAL 1`, `expiryDate 2027-01-30` (발급일 +60일) |

- Status 목록은 **(반납번호 × 계약 × 장비타입)** 단위로 행이 나뉜다. Unit No. 검색 시 해당 유닛의 계약 행만 나온다.
- Equip Type: 목록은 코드(`D4H`), 상세 모달은 풀네임(`40' Dry High Cube`).
- Contract 신규 형식 `LT-HEUNG-<번호>` 확인 (기존 `LT-HALINE-<번호>`, `DF-HNGA<5자리>` 와 병존).

### 0-6. 취소 경로

- Status → `View` 모달에 **`Void Order`** 버튼 (`allowToVoid: "Y"`), 유닛별 `isAllowDelete: "Y"`. **클릭 미검증** — 취소 자동화 시 별도 분석 필요.

### 0-7. 기존 스크래퍼(`flor.py`) 영향

- `el-*` 셀렉터 의존 전 구간(탭 전환, Search By 라디오, Unit Number placeholder, el-select, 스텝 판정, `+` 펼침, Step3 파싱) 이 동작하지 않음 → 개편 대응 필요. 계획: `PLAN_site_revamp_202612.html`.
- `REDELIV_URL` 은 리다이렉트로 당분간 동작하나 새 URL 로 교체 권장.

---

## 1. 로그인

| 항목 | 값 |
|------|-----|
| 로그인 URL | `https://www.florens.com/official-pc/login#/` |
| 로그인 폼 | Florens ID + Password (2 필드) |
| 추가 보안 | **슬라이드 캡차 (단순 좌→우 드래그)** |
| 로그인 후 이동 | `https://www.florens.com/user/home#/` |
| 도메인 베이스 | `https://www.florens.com/` |

### 자격증명 환경변수 키

| 선사 | ID 키 | PW 키 |
|------|-------|-------|
| 장금상선 (SK) | `SK_FLOR_ID` | `SK_FLOR_PW` |
| 흥아라인 (HA) | `HA_FLOR_ID` | `HA_FLOR_PW` |

### 슬라이더 처리

- 단순한 좌→우 드래그 슬라이드 (퍼즐/이미지 매칭 없음)
- DOM 구조:
  - `.slider-captcha` / `.slider-container` (외곽, 312×24)
  - `.slider-track` (레일, 312×2)
  - `.slider-bar` (채워지는 fill, 0 → 288px)
  - `.slider-button-wrapper` / `.slider-button` (드래그 핸들, 24×24)
- Playwright 자동화:
  - 핸들 중심에서 시작 → 트랙 끝까지 약 288px 드래그
  - 30 step ease-out + 약간의 Y noise → 인간형 곡선
  - 검증된 동작 (실측 2026-05-14)
- 슬라이드 만으로는 로그인 안 됨 → **Sign-in 버튼 추가 클릭** 필요

### 로그인 후 사용자 표시

상단 우측에 사용자 코드 표시:
- SK: `SKRCMT`
- HA: `YEONG`

---

## 2. 주요 메뉴 / 진입 경로

로그인 후 `/user/home#/` 대시보드에 "Web Functions" 6개 그리드:
- Booking / **Redelivery** / Replacement Value / Maintenance & Repair / Management Report

| 페이지 | URL | 용도 |
|--------|-----|------|
| 사용자 홈 | `/user/home#/` | 대시보드 |
| Redelivery (Apply/Status 탭) | `/func/redelivery#/` | **반납 신청 + 이력 조회** |

> 상단 메뉴는 hover 드롭다운이므로 직접 URL 진입이 가장 확실.

### 백엔드 단서

페이지 HTML에 다음 hidden form 발견:
- `action=https://florensfm.florens.com:10043/psp/fmp8/?cmd=login&languageCd=ENG`
- `name=userid` / `name=pwd` (PeopleSoft 스타일)

→ 프론트는 Vue SPA, 백엔드는 PeopleSoft 기반 추정. 자동화에는 SPA 화면 조작으로 충분.

---

## 3. Redelivery 페이지 구조

### 탭 (2개)

| 탭 | 용도 |
|----|------|
| **Apply Redelivery** | 신규 반납 신청 (3단계 위저드) |
| **Redelivery Status** | 발급 이력/현황 조회 |

### Apply Redelivery — 3단계 위저드

```
[1] Select Depot          [2] Enter Unit Numbers          [3] Completed
 (Customer/Port/Depot)     (컨테이너 번호 입력)              (5분 내 제출)
       Next →                     Next →                Confirm Redelivery Order
```

#### Step 1 필드 (확인됨)

| 라벨 | 위젯 | 비고 |
|------|------|------|
| Customer ID | 라디오 (`SINOKOR` 등) | 계약 고객. 단일 선택 |
| Port | Element UI 드롭다운 (`el-select`) | "Please select the port according to the terms of contract" |
| Depot | Element UI 드롭다운 | "Please select" — Port 종속 추정 |

→ Vue.js + Element UI. 네이티브 `<select>` 없음. `el-input__inner` 텍스트 인풋 클릭 시 옵션 패널 열림.

#### Step 2/3

- Step 2: 컨테이너 번호 입력 (UI 미확인 — Next 클릭 필요)
- Step 3: **Confirm Redelivery Order** 버튼 (실 발급 추정) + "Submit within 5 minutes" 시간 제약 안내
- Back / Next 버튼으로 단계 이동

---

## 4. Redelivery Status — 이력 조회

### 검색 옵션 (라디오)

- **Redelivery No.** (기본 선택, 단일 Ref 입력)
- **Unit No.** (컨테이너 번호 입력)
- **Advanced Options** (다중 필터: Status, Depot 등)

빈 검색 시 토스트: `Please specify Redelivery Number`.

### 결과 테이블 헤더

```
Port: | Depot: | Redelivery No. | Status | Contract | Order Date | Equip Type | Order Qty | MOV Qty | BAL Qty | More
```

> `Port:` / `Depot:` 의 콜론은 필터 라벨일 수 있음 (테이블 헤더가 아닌 상단 위젯). 행 데이터 매핑은 9개 컬럼이 명확.

### 실측 예 (HA / DFSU7591613, 2026-05-14)

| 컬럼 | 값 |
|------|-----|
| Redelivery No. | **`PPR70283`** (PPR + 5자리) |
| Status | `Closed` |
| Contract | `DF-HNGA20008` |
| Order Date | `2026-04-01` |
| Equip Type | `40' Dry High Cube` |
| Order Qty | 1 |
| MOV Qty | 1 |
| BAL Qty | 0 |
| More | `+` 버튼 (상세 펼침) |

### 의미

- **반납번호 형식**: `PPR<5자리숫자>` (예: `PPR70283`). TRIT의 ABUSG/RA / GOLD의 RA와 다름.
- **Status 값**: `Closed` 확인됨. 다른 상태(Active/Pending/Cancelled 등) 추가 수집 필요.
- **Contract prefix**: `DF-HNGA<###>` (HA), `DF-SINK<###>` 예상 (SK)
- **Equip Type**: 영문 텍스트 (`40' Dry High Cube`, `20' Dry Standard`, ...)
- **Qty 흐름**: Order Qty → MOV (movement, 실 이동 수량) → BAL (잔여 수량 = Order − MOV)

---

## 5. 반납번호 / 데이터 형식 정리

| 항목 | 형식 | 예 |
|------|------|-----|
| 컨테이너 prefix (Florens owned) | `DFSU`, `FSCU`, `FCIU`, `FBLU` | `DFSU7591613`, `FSCU5896157`, `FCIU9719973`, `FBLU0011348` |
| 반납번호 (현재 활성) | `PPR<5자리>` | `PPR70283` |
| 반납번호 (과거 closed) | `PPF<5자리>` | `PPF50839` (2020년 발급) — 시리즈가 시기별로 다를 가능성 |
| Contract (HA, 신규) | `LT-HALINE-<번호>` | `LT-HALINE-02` |
| Contract (HA, 과거 형식) | `DF-HNGA<5자리>` | `DF-HNGA20008` (2026 시점에도 잔재) |
| Contract (SK, 추정) | `LT-SINKO-<번호>` 또는 `DF-SINK<5자리>` | _(미확인)_ |
| Port 코드 | UN/LOCODE 5자리 | `KRPUS`(부산), `KRINC`(인천), `KRSEL`(서울) |
| Depot 코드 | Port코드 + 2자리 | `KRPUS07` (YoungJin CY) |
| Equip Type 코드 | 3자리 | `R4H` (40' Reefer High-Cube) |
| Equip Type 풀네임 | 자유 문자열 | `40' Dry High Cube`, `40' Reefer High-Cube` |
| Order Date | `YYYY-MM-DD` | `2026-04-01` |

---

## 6. 신규 발급 흐름 — 실 발급 검증 완료 (2026-05-14)

### 실 발급 E2E 결과

| 단계 | 입력/동작 | 결과 |
|------|----------|------|
| 입력 | HA / `DFSU7526412` / Port=INCHON / Depot=(KRINC08) The Logis New Port CY | — |
| Step 1~3 자동화 | 폼 입력 → Next → Next → Confirm Redelivery Order | 성공 |
| 발급된 반납번호 | **`PPR77147`** | — |
| Status | `Open` (즉시 활성, Pending 단계 없음) | — |
| Contract | `DF-HNGA20008A` | — |
| Order Date | `2026-05-14` | 발급 당일 |
| Equip Type | `40' Dry High Cube` | — |
| Qty | Order=1, MOV=0, BAL=1 | 이동 전 |

→ **Florens는 Confirm 클릭 시 즉시 발급 + `Open` 상태로 활성**. TRIT의 Pending Create 단계 없음.

---

## 7. 신규 발급 흐름 — 거부 케이스 실측 (2026-05-14)

### 확인된 흐름

1. `/func/redelivery#/` 진입 (Apply Redelivery 탭 기본 활성)
2. **Step 1** — Customer ID 라디오 선택 + Port + Depot
3. **Next** → **Step 2**
4. **Step 2** — Unit Numbers textarea 입력 (줄바꿈 구분, 최대 100개)
5. **Next** → **Step 3**
6. Step 3 — Florens 자체 사전 검증으로 거부 가능 행 표시
   - 모두 무효 시 **`Confirm Redelivery Order` 버튼이 disabled** (안전)
   - 유효 행 있을 시 버튼 활성 → 클릭 시 실 발급

### Step 1 — Customer ID 라디오

| 선사 | Customer ID 값 |
|------|---------------|
| 장금상선 (SK) | `SINOKOR` |
| 흥아라인 (HA) | `HALINE` |

### Step 1 — Port 드롭다운 (HA 계약 기준, 총 168개)

한국 항구 3개 가용:
- `INCHON (KRINC)`
- **`PUSAN (KRPUS)`** ← 부산은 "PUSAN" 표기 (BUSAN 아님)
- `SEOUL (KRSEL)`

옵션 텍스트 포맷: `<도시명> (<5자리코드>)`. 코드는 5글자 (국가2 + 도시3).

### Step 1 — Depot 드롭다운

Port 선택 후 동적 활성. 옵션 텍스트 포맷: `(<DEPOT_CODE>) <Depot 풀네임>` (예: `(KRPUS07) YoungJin CY`).
**Depot마다 반납 가능 컨테이너 타입 제한**:
- Reefer 미수용 depot 존재 (예: YoungJin CY)
- Dry 전용 depot, 양쪽 모두 수용 depot 등 다양

### Step 2 — Unit Numbers textarea

```html
<textarea placeholder="A maximum of 100 redelivery can be applied at a time, please use separate by the specified symbol (only support enter)." class="el-textarea__inner">
```

- 다중 입력 가능 (줄바꿈 구분, 최대 100개)
- TRIT/GOLD와 달리 single text input이 아니어서 일괄 처리 가능

### Step 3 — 사전 검증 결과 화면

**거부 행 컬럼** (관찰):
| # | 컬럼 (추정) | 예 |
|---|------------|-----|
| 1 | Unit Number | `FSCU5896157` |
| 2 | Contract | `LT-HALINE-02` |
| 3 | Equip Type 코드 | `R4H` (= 40' Reefer High-Cube) |
| 4 | 거부 사유 | `This Depot ((KRPUS07) YoungJin CY), is incapable of accepting reefer turn-in, please enter another location or unit number.` |

**유효 행** (미캡처): 추정 컬럼은 Status 탭과 유사 — Unit / Contract / Equip Type / Order Qty 등.

### Step 3 — Confirm Redelivery Order 버튼 (실 발급)

- 클래스: `el-button el-button--primary` (활성) / `... is-disabled` (비활성)
- **모든 단위가 invalid이면 disabled 상태로 노출** → 클릭 무의미, 안전 가드
- 유효 단위 있을 시 활성. 클릭 = `PPR<5자리>` 즉시 발급 추정 (TRIT의 Pending 단계 없음)

### 확인된 거부 사유 예시

| 거부 사유 | 의미 |
|----------|------|
| `This Depot ((<DEPOT_CODE>) <NAME>), is incapable of accepting reefer turn-in, please enter another location or unit number.` | Depot이 reefer 미수용 — 다른 depot/unit 입력 필요 |

> 추가 사유는 실 운영 중 수집.

### 자동화 시 주의사항

- **Element UI 드롭다운**: Playwright의 `click()` / `scroll_into_view_if_needed()` 가 가시성 판정으로 실패할 수 있음. **JS `evaluate`로 `target.scrollIntoView() + target.click()` 직접 호출**이 안정적.
- **드롭다운 옵션 다수**: 168개 → 스크롤 가능 영역. 화면 보이는 li만 매칭하려면 `offsetParent !== null` 필터.
- **다중 컨테이너 입력**: textarea에 `\n` 구분으로 일괄 입력. TRIT/GOLD보다 효율적.
- **Confirm disabled 체크**: 클릭 전에 `classList.contains('is-disabled')` 확인 → false-positive 방지.
- **5분 시간 제약**: Step 3 도달 후 빠르게 처리 (자동화에서는 사실상 즉시 처리이므로 문제 없음).

---

## 7. 주의사항

- **슬라이더 캡차**: 단순형이지만 향후 Florens가 강화할 가능성 — 변경 시 즉시 분석 갱신.
- **Sign-in 버튼**: 슬라이더 통과만으로는 로그인 진행 안 됨. 별도 클릭 필수.
- **PeopleSoft 백엔드**: Florens Fleet Manager 본체는 별도 시스템(`florensfm.florens.com:10043`). 일부 기능이 그쪽으로 리다이렉트될 가능성.
- **시간 제약**: Step 3 5분 룰 — 자동화에서 단계 사이 sleep 과도하게 두지 말 것.
- **계정 보호**: 본 문서 및 ANALYSIS.md에 실 ID/PW 기재 금지.

---

## 8. 선사 차이점 (SK / HA)

| 항목 | SK (장금상선) | HA (흥아라인) |
|------|--------------|--------------|
| 환경변수 키 | `SK_FLOR_ID`, `SK_FLOR_PW` | `HA_FLOR_ID`, `HA_FLOR_PW` |
| 로그인 후 사용자 표시 | `SKRCMT` | `YEONG` |
| Customer ID (Step 1) | `SINOKOR` | _(미확인 — 추정 `HEUNGA` 또는 유사)_ |
| Contract prefix | `DF-SINK<###>` (추정) | `DF-HNGA<###>` (확인됨) |

> 화면 구조는 동일. 차이는 자격증명과 데이터 prefix뿐.

---

## 9. 자동화 활용 전략 (확정)

> **중요**: 본 시스템의 "조회" 의도는 **"오늘 이 컨테이너를 반납할 수 있는가?"** 이다. 따라서 **Apply Redelivery가 1차 경로**이고, Status 탭은 **신규 발급된 PPR의 상세 보강용**(또는 거부 케이스의 과거 이력 확인용)으로만 사용한다.

| 시나리오 | 권장 경로 | 1차/보조 |
|---------|----------|---------|
| **반납 가능 여부 / 가용 캡 / 거부 사유 확인 (메인 조회)** | **Apply Redelivery 3단계** | **1차** |
| 신규 발급 후 PPR 상세(Depot, Expiry 등) 보강 | Redelivery Status 탭 → Unit/Ref 검색 | 보조 (Apply 완료 후) |
| 거부된 컨테이너의 과거 이력(이전 PPR/완료 등) 확인 | Redelivery Status 탭 → Unit No. 검색 | 보조 (필요 시) |

### ⚠️ 1차 구현(2026-05-14)의 설계 오류

초기 구현(`scraper/scrapers/flor.py`)은 **Status 탭을 1차 조회 경로**로 사용했음. 이는 잘못된 설계이며 다음 증상을 유발:

- 수 년 전 closed PPR(예: `PPF50838` 2020-11-10) 을 현재 가용 정보처럼 반환
- Apply Redelivery 단계에서만 노출되는 거부 사유(over caps, depot 불수용 등) 미캡처
- 사용자가 "지금 이 컨테이너 반납 가능?"이라고 묻는데 시스템은 "예전에 반납된 적 있음"으로 답하는 의미 차이 발생

→ 재설계 진행: `IMPLEMENTATION_PLAN.md` 참조.

---

## 9-1. 화면 전환 타이밍 관찰 (2026-11-06, 속도 개선 작업 시 정리)

> 상세: `PLAN_query_speedup.html`

- **Confirm 직후 번호 미노출**: Confirm Redelivery Order 클릭 후 화면에는 "Please confirm in N seconds" 류 문구만 보이고 PPR 번호가 없음. Status 탭도 직후 재검색하면 행 없음 → **수 분 뒤에야 `PPxNNNNN / Open` 반영**. 따라서 Confirm 직후 Status 재조회는 의미 없음 (스크래퍼는 재조회하지 않고 "발급 요청 완료" 로 응답, 번호는 [Status 조회] 버튼으로 확인).
- **Apply 위저드 단계 식별**: Element UI steps `.el-step__title.is-process` 텍스트가 현재 단계 — `Select Depot` → `Enter Unit Numbers` → `Completed`. Step2 는 `textarea.el-textarea__inner`, Step3 는 결과 테이블 행 또는 Confirm 버튼 가시로 렌더 완료 판정.
- **Status 탭 검색 응답**: Element UI 로딩 마스크 `.el-loading-mask` 가 떴다 사라지면 응답 도착. 이전 검색의 잔존 행이 남아 있으므로 "행 존재" 만으로는 결과 도착 판정 불가 → 클릭 전 테이블 텍스트 스냅샷과 비교.
- **Status 검색 백엔드 API (2026-11-06 로그 캡처)**: Search 클릭 시 `GET https://www.florens.com/func/redelivery/order/list?custId=HALINE&resultCount=-1&from=&to=&status=&port=&oid=&unit=<컨테이너>&...` XHR 1회, 응답 200 (약 1.2초). 세션 쿠키 기반이므로 향후 브라우저 없이 직접 호출하는 방식(계획서 7번 장기안) 검토 시 출발점. 응답 JSON 구조는 미캡처.
- **Customer ID 라디오 숨김**: 옵션이 1개인 계정(HA → HALINE)은 Step1 의 Customer ID form-group 이 `display:none`. 가시성 기반 대기 조건에 라디오를 넣으면 안 됨.
- **탭 DOM 잔존**: Apply / Status 두 탭 패널이 모두 DOM 에 남아 있음(비활성은 display:none). Status 탭에서 +More 로 펼친 상세표(수백~천 행)가 Apply Step3 파싱에 섞인 사례 있음 → 파싱은 `offsetParent !== null` 인 가시 행만 대상으로 하고, 펼친 행은 추출 후 다시 접음.

## 10. 후속 작업

- `IMPLEMENTATION_PLAN.md` (Apply Redelivery 1차 재설계) — 작성 중
- 거부 사유 카탈로그 (over caps, depot 불수용, 이미 활성 PPR, 이전 반납 완료 등) — 실 데이터 수집 후 보강
