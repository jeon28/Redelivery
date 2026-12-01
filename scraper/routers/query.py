from fastapi import APIRouter
from pydantic import BaseModel
from typing import List, Literal, Optional

router = APIRouter()


class QueryRequest(BaseModel):
    company: str
    lessor: str
    region: str
    containers: List[str]
    # FLOR Apply Redelivery: 사용자 명시 depot 옵션 문자열 (현 시점엔 프론트 UI 미구현,
    # 향후 BUSAN/GWANGYANG 등 default 없는 Port에 대해 드롭다운으로 채워질 자리).
    depot: Optional[str] = None
    # FLOR: 표준 prefix(DFSU/FSCU/FCIU/FBLU)가 아닌 번호도 그대로 조회할지.
    # 프론트가 사용자에게 확인받은 뒤 true 로 보낸다. 기본은 넘버오류 처리.
    allow_other_prefix: bool = False


class ContainerResult(BaseModel):
    container_no: str
    available: bool
    # 3상태 분류. None이면 프론트가 available 불리언에서 추론 (하위호환).
    # number_error: FLOR 등에서 타사 prefix/형식 오류 컨테이너를 명시 분류 (프론트 '🔢 넘버오류' 표시).
    status: Optional[Literal["available", "completed", "unavailable", "number_error"]] = None
    # 'M/D' (예: '5/13'). completed 행에서 사용. 그 외엔 None.
    completed_date: Optional[str] = None
    depot: Optional[str] = None
    booking_ref: Optional[str] = None
    over_caps: Optional[int | str] = None   # FLOR 은 "잔여/전체" 문자열
    close_date: Optional[str] = None
    reason: Optional[str] = None


class QueryResponse(BaseModel):
    results: List[ContainerResult]


@router.post("/query", response_model=QueryResponse)
async def query_containers(req: QueryRequest):
    """
    Phase 1: Mock 응답 반환
    Phase 2: 실제 임대사별 스크래퍼 호출
    """
    from scrapers.base import get_scraper

    scraper = get_scraper(req.company, req.lessor)
    if scraper is None:
        # 지원하지 않는 임대사는 Mock 데이터 반환
        results = _mock_results(req.containers)
    else:
        if hasattr(scraper, "allow_other_prefix"):
            scraper.allow_other_prefix = req.allow_other_prefix
        results = await scraper.run(req.containers, req.region, depot=req.depot)

    return QueryResponse(results=results)


def _mock_results(containers: List[str]) -> List[ContainerResult]:
    results = []
    for i, no in enumerate(containers):
        if i % 2 == 0:
            results.append(ContainerResult(
                container_no=no,
                available=True,
                depot="INC05 - SEUNG JIN ENTERPRISES",
                booking_ref=f"TKE{i:04d}",
                over_caps=1,
                close_date="2026-MAY-31",
                reason=None,
            ))
        else:
            results.append(ContainerResult(
                container_no=no,
                available=False,
                depot=None,
                booking_ref=None,
                over_caps=None,
                close_date=None,
                reason="CONTAINERS NOT HIRED BY SINOK1",
            ))
    return results
