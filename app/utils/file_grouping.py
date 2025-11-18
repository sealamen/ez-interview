"""
파일명 기반 지원자 그룹화 유틸리티
- 파일명 파싱: {이름}_{이력서|포트폴리오}.확장자
- 지원자별 파일 그룹화
- 동명이인 처리
"""

import re
import os
from typing import Dict, List, Tuple


def parse_filename(filename: str) -> Tuple[str, str, bool]:
    """
    파일명에서 지원자 이름과 파일 타입 추출
    
    Args:
        filename: "홍길동_이력서.pdf" 또는 "김철수_포트폴리오.hwp"
    
    Returns:
        (name, file_type, is_valid)
        - name: 지원자 이름
        - file_type: "resume" | "portfolio"
        - is_valid: 형식이 올바른지 여부
    
    Examples:
        >>> parse_filename("홍길동_이력서.pdf")
        ("홍길동", "resume", True)
        
        >>> parse_filename("김철수_포트폴리오.docx")
        ("김철수", "portfolio", True)
        
        >>> parse_filename("잘못된파일.pdf")
        ("", "", False)
    """
    # 확장자 제거
    name_without_ext = filename.rsplit('.', 1)[0]
    
    # 패턴: {이름}_{이력서|포트폴리오}
    pattern = r'^(.+?)_(이력서|포트폴리오)$'
    match = re.match(pattern, name_without_ext)
    
    if not match:
        return ("", "", False)
    
    name = match.group(1).strip()
    type_korean = match.group(2)
    
    # 빈 이름 체크
    if not name:
        return ("", "", False)
    
    file_type = "resume" if type_korean == "이력서" else "portfolio"
    
    return (name, file_type, True)


def group_files_by_candidate(file_list: List[str]) -> Tuple[Dict[str, Dict[str, str]], List[str]]:
    """
    파일 목록을 지원자별로 그룹화
    
    Args:
        file_list: 파일 경로 리스트
    
    Returns:
        (valid_candidates, invalid_files)
        - valid_candidates: {
            "홍길동": {"resume": "path/to/홍길동_이력서.pdf", "portfolio": "path/to/홍길동_포트폴리오.pdf"},
            "김철수": {"resume": "path/to/김철수_이력서.pdf"}  # 포트폴리오 없어도 OK
          }
        - invalid_files: 제외된 파일 리스트 (파일명, 사유)
    
    Rules:
        1. 이력서가 있어야 유효한 지원자
        2. 포트폴리오는 선택사항
        3. 동명이인(같은 이름에 이력서 2개 이상) → 전부 제외
        4. 파일명 양식 불일치 → 제외
    """
    candidates = {}
    invalid_files = []
    
    # Step 1: 파일명 파싱 및 1차 그룹화
    for file_path in file_list:
        filename = os.path.basename(file_path)
        name, file_type, is_valid = parse_filename(filename)
        
        if not is_valid:
            invalid_files.append({
                "filename": filename,
                "reason": "파일명 양식 불일치 (형식: 이름_이력서.pdf 또는 이름_포트폴리오.pdf)"
            })
            continue
        
        if name not in candidates:
            candidates[name] = {}
        
        # 중복 파일 타입 체크 (같은 이름에 이력서 2개 또는 포트폴리오 2개)
        if file_type in candidates[name]:
            invalid_files.append({
                "filename": filename,
                "reason": f"동명이인 또는 중복 파일 ({name})"
            })
            # 해당 지원자 전체를 invalid 표시 (나중에 제거)
            candidates[name]["_invalid"] = True
            continue
        
        candidates[name][file_type] = file_path
    
    # Step 2: 유효성 검증
    valid_candidates = {}
    
    for name, files in candidates.items():
        # invalid 표시된 지원자 제외
        if files.get("_invalid"):
            # 해당 지원자의 모든 파일을 invalid_files에 추가
            for file_type, file_path in files.items():
                if file_type != "_invalid":
                    invalid_files.append({
                        "filename": os.path.basename(file_path),
                        "reason": f"동명이인 제외 ({name})"
                    })
            continue
        
        # 이력서가 없으면 제외
        if "resume" not in files:
            # 포트폴리오만 있는 경우
            if "portfolio" in files:
                invalid_files.append({
                    "filename": os.path.basename(files["portfolio"]),
                    "reason": f"이력서 누락 ({name})"
                })
            continue
        
        # 유효한 지원자
        valid_candidates[name] = files
    
    return valid_candidates, invalid_files


def get_candidate_summary(valid_candidates: Dict[str, Dict[str, str]], 
                          invalid_files: List[Dict[str, str]]) -> Dict:
    """
    그룹화 결과 요약
    
    Returns:
        {
            "total_candidates": 10,
            "with_portfolio": 7,
            "without_portfolio": 3,
            "invalid_count": 5,
            "candidates": ["홍길동", "김철수", ...]
        }
    """
    with_portfolio = sum(1 for files in valid_candidates.values() if "portfolio" in files)
    without_portfolio = len(valid_candidates) - with_portfolio
    
    return {
        "total_candidates": len(valid_candidates),
        "with_portfolio": with_portfolio,
        "without_portfolio": without_portfolio,
        "invalid_count": len(invalid_files),
        "candidates": list(valid_candidates.keys())
    }


def group_files_by_candidate_objects(uploaded_files: List[Dict]) -> Tuple[Dict[str, Dict], List[Dict]]:
    """
    업로드된 파일 객체를 지원자별로 그룹화
    
    Args:
        uploaded_files: [
            {"filename": "홍길동_이력서.pdf", "file_obj": <FileStorage>},
            {"filename": "홍길동_포트폴리오.pdf", "file_obj": <FileStorage>},
            ...
        ]
    
    Returns:
        (valid_candidates, invalid_files)
        - valid_candidates: {
            "홍길동": {
                "resume": {"filename": "홍길동_이력서.pdf", "file_obj": <FileStorage>},
                "portfolio": {"filename": "홍길동_포트폴리오.pdf", "file_obj": <FileStorage>}
            }
          }
        - invalid_files: 제외된 파일 리스트
    """
    candidates = {}
    invalid_files = []
    
    # Step 1: 파일명 파싱 및 그룹화
    for file_info in uploaded_files:
        filename = file_info["filename"]
        name, file_type, is_valid = parse_filename(filename)
        
        if not is_valid:
            invalid_files.append({
                "filename": filename,
                "reason": "파일명 양식 불일치 (형식: 이름_이력서.pdf 또는 이름_포트폴리오.pdf)"
            })
            continue
        
        if name not in candidates:
            candidates[name] = {}
        
        # 중복 파일 타입 체크
        if file_type in candidates[name]:
            invalid_files.append({
                "filename": filename,
                "reason": f"동명이인 또는 중복 파일 ({name})"
            })
            candidates[name]["_invalid"] = True
            continue
        
        candidates[name][file_type] = file_info
    
    # Step 2: 유효성 검증
    valid_candidates = {}
    
    for name, files in candidates.items():
        # invalid 표시된 지원자 제외
        if files.get("_invalid"):
            for file_type, file_info in files.items():
                if file_type != "_invalid":
                    invalid_files.append({
                        "filename": file_info["filename"],
                        "reason": f"동명이인 제외 ({name})"
                    })
            continue
        
        # 이력서가 없으면 제외
        if "resume" not in files:
            if "portfolio" in files:
                invalid_files.append({
                    "filename": files["portfolio"]["filename"],
                    "reason": f"이력서 누락 ({name})"
                })
            continue
        
        # 유효한 지원자
        valid_candidates[name] = files
    
    return valid_candidates, invalid_files
