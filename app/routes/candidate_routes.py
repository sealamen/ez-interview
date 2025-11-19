"""
지원자 풀 관리 라우트
- 지원자 등록/조회/삭제
- 서류 전형 실행
- 면접 세션 관리
"""

from flask import Blueprint, request, jsonify, send_from_directory
import os
import uuid
import json
from datetime import datetime
from typing import Dict
from app.db.db_connection import get_connection
from app.utils.file_utils import extract_text_from_file, save_uploaded_file_to_storage
from app.utils.document_structurer import structure_resume, structure_jd
from app.utils.semantic_chunker import chunk_structured_resume, chunks_to_text_with_metadata
from app.utils.rag_indexer import insert_resume_jd_embeddings
from app.agents.screening_agent import ScreeningAgent
from app.utils.file_grouping import group_files_by_candidate, get_candidate_summary, group_files_by_candidate_objects
from app.utils.embedding import get_embeddings
from app.utils.text_splitter import split_text
import shutil

candidate_routes = Blueprint('candidate_routes', __name__)


# ============================================
# 1. 지원자 풀 임베딩 API
# ============================================

@candidate_routes.route('/api/candidates/upload-folder', methods=['POST'])
def upload_candidates_from_folder():
    """
    특정 폴더의 이력서 파일들을 일괄 임베딩
    
    Request Body:
    {
        "folder_path": "C:/resumes/",
        "file_extensions": [".pdf", ".docx", ".txt"]  // 옵션
    }
    
    Response:
    {
        "success": true,
        "total_files": 10,
        "success_count": 9,
        "failed_count": 1,
        "candidates": [{"candidate_id": "...", "anonymous_id": "지원자_A3F2", ...}],
        "errors": [{"filename": "...", "error": "..."}]
    }
    """
    try:
        data = request.get_json()
        folder_path = data.get('folder_path')
        extensions = data.get('file_extensions', ['.pdf', '.docx', '.txt', '.hwp'])
        
        if not folder_path or not os.path.exists(folder_path):
            return jsonify({"success": False, "error": "폴더 경로가 유효하지 않습니다."}), 400
        
        print(f"\n📁 [일괄 임베딩] 폴더: {folder_path}")
        
        # 폴더 내 파일 목록
        files = []
        for filename in os.listdir(folder_path):
            if any(filename.lower().endswith(ext) for ext in extensions):
                files.append(os.path.join(folder_path, filename))
        
        print(f"   - 발견된 파일: {len(files)}개")
        
        if not files:
            return jsonify({"success": False, "error": "이력서 파일이 없습니다."}), 400
        
        # 각 파일 처리
        results = []
        errors = []
        
        for idx, file_path in enumerate(files, 1):
            filename = os.path.basename(file_path)
            print(f"\n[{idx}/{len(files)}] {filename} 처리 중...")
            
            try:
                candidate_data = process_single_resume(file_path, filename)
                results.append(candidate_data)
                print(f"   ✅ 성공: {candidate_data['anonymous_id']}")
            except Exception as e:
                errors.append({"filename": filename, "error": str(e)})
                print(f"   ❌ 실패: {e}")
        
        return jsonify({
            "success": True,
            "total_files": len(files),
            "success_count": len(results),
            "failed_count": len(errors),
            "candidates": results,
            "errors": errors
        }), 200
        
    except Exception as e:
        print(f"❌ [일괄 임베딩] 실패: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


@candidate_routes.route('/api/candidates/upload-single', methods=['POST'])
def upload_single_candidate():
    """
    단일 이력서 파일 업로드 및 임베딩
    
    Form Data:
    - file: 이력서 파일
    - position: 지원 포지션 (선택)
    
    Response:
    {
        "success": true,
        "candidate_id": "...",
        "anonymous_id": "지원자_A3F2",
        ...
    }
    """
    try:
        if 'file' not in request.files:
            return jsonify({"success": False, "error": "파일이 없습니다."}), 400
        
        file = request.files['file']
        if file.filename == '':
            return jsonify({"success": False, "error": "파일명이 없습니다."}), 400
        
        # 지원 포지션 받기
        position = request.form.get('position', '')
        
        # 파일명에서 경로 제거 (폴더 업로드 시 경로가 포함될 수 있음)
        filename = os.path.basename(file.filename)
        
        # 세션 ID 생성 (UUID)
        session_id = str(uuid.uuid4())
        
        # 파일 타입 판별 (파일명에 '포트폴리오' 또는 'portfolio' 포함 여부)
        file_type = 'portfolio' if ('포트폴리오' in filename.lower() or 'portfolio' in filename.lower()) else 'resume'
        
        # 처리
        candidate_data = process_single_resume(file, filename, session_id, file_type, position)
        
        return jsonify({
            "success": True,
            **candidate_data
        }), 200
        
    except Exception as e:
        print(f"❌ [단일 업로드] 실패: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


def process_single_resume(file_obj, filename: str, session_id: str, file_type: str = 'resume', position: str = '') -> dict:
    """
    단일 이력서 파일 처리 (텍스트 추출 → 구조화 → 임베딩 → DB 저장)
    
    Args:
        file_obj: Flask 파일 객체
        filename: 파일명
        session_id: 세션 ID
        file_type: 파일 타입 ('resume' or 'portfolio')
        position: 지원 포지션
    
    Returns:
        dict: 지원자 정보 (candidate_id, anonymous_id, ...)
    """
    # 1️⃣ 파일 저장
    print(f"   1️⃣ 파일 저장 중... (session_id: {session_id}, type: {file_type})")
    
    # uploads 폴더 생성
    save_dir = 'uploads'
    os.makedirs(save_dir, exist_ok=True)
    
    # 파일명을 세션ID_타입.확장자 형식으로 변경
    file_ext = os.path.splitext(filename)[1]  # 확장자 추출 (.pdf, .docx 등)
    new_filename = f"{session_id}_{file_type}{file_ext}"
    
    # 파일 저장
    saved_file_path = os.path.join(save_dir, new_filename)
    file_obj.save(saved_file_path)
    print(f"      ✅ 파일 저장: {saved_file_path}")
    
    # 2️⃣ 텍스트 추출
    print(f"   2️⃣ 텍스트 추출 중...")
    resume_text = extract_text_from_file(saved_file_path)
    print(f"      ✅ {len(resume_text)}자 추출")
    
    # 3️⃣ 구조화
    print(f"   3️⃣ 이력서 구조화 중...")
    structured_resume_obj = structure_resume(resume_text)
    # Pydantic 객체 → dict 변환
    structured_resume = structured_resume_obj.model_dump() if hasattr(structured_resume_obj, 'model_dump') else structured_resume_obj.dict()
    print(f"      ✅ 구조화 완료")
    
    # 실명 추출 (구조화 결과에서)
    candidate_name = structured_resume.get('basic_info', {}).get('name', 'Unknown')
    # 만약 이름이 '지원자_' 형식이면 파일명에서 추출 시도
    if candidate_name.startswith('지원자_') or candidate_name == 'Unknown':
        # 파일명에서 이름 추출 (예: '김철수_이력서.pdf' -> '김철수')
        name_from_file = filename.split('_')[0] if '_' in filename else os.path.splitext(filename)[0]
        candidate_name = name_from_file if name_from_file else 'Unknown'
    
    # 4️⃣ DB 저장 (candidates 테이블)
    print(f"   4️⃣ DB 저장 중...")
    conn = get_connection()
    cur = conn.cursor()
    
    # candidates 테이블에 실명 저장
    cur.execute("""
        INSERT INTO interview.candidates 
        (session_id, name, status, position)
        VALUES (%s, %s, %s, %s)
        RETURNING session_id, uploaded_at
    """, (
        session_id,
        candidate_name,  # 실명 저장
        'pending',
        position
    ))
    
    result = cur.fetchone()
    print(f"      🔍 RETURNING 결과: {result}")
    
    if not result or len(result) < 2 or result[1] is None:
        print(f"      ⚠️  uploaded_at이 None입니다. datetime.now() 사용")
        uploaded_at = datetime.now()
    else:
        uploaded_at = result[1]
    
    print(f"      ✅ candidates 테이블 저장 완료: {session_id} ({candidate_name})")
    
    # files 테이블에 파일 정보 저장
    cur.execute("""
        INSERT INTO interview.files 
        (session_id, type, original_filename, file_path)
        VALUES (%s, %s, %s, %s)
        RETURNING id
    """, (
        session_id,
        file_type,  # 'resume' or 'portfolio'
        filename,  # 원본 파일명
        new_filename  # 파일명만 저장 (uploads/ 제외)
    ))
    
    file_id = cur.fetchone()[0]
    print(f"      ✅ files 테이블 저장 완료: file_id={file_id}")
    
    conn.commit()
    cur.close()
    conn.close()
    
    # 5️⃣ 시맨틱 청킹
    print(f"   5️⃣ 시맨틱 청킹 중...")
    from app.utils.schemas import StructuredResume
    from pydantic import parse_obj_as
    
    # dict → Pydantic 객체 변환
    resume_obj = parse_obj_as(StructuredResume, structured_resume)
    chunks = chunk_structured_resume(resume_obj)
    chunks_with_metadata = chunks_to_text_with_metadata(chunks)
    
    print(f"      ✅ {len(chunks_with_metadata)}개 청크 생성")
    
    # 6️⃣ 임베딩 및 RAG 저장
    print(f"   6️⃣ 임베딩 생성 및 RAG 저장 중...")
    
    doc_id = insert_resume_jd_embeddings(
        session_id=session_id,
        file_name=new_filename,
        doc_type='resume',
        chunks_with_metadata=chunks_with_metadata
    )
    
    print(f"      ✅ RAG 임베딩 완료: doc_id={doc_id}")
    
    return {
        'session_id': session_id,
        'name': candidate_name,
        'original_filename': filename,
        'saved_filename': new_filename,
        'file_type': file_type,
        'uploaded_at': uploaded_at.isoformat() if uploaded_at else None,
        'chunks_count': len(chunks_with_metadata)
    }


# ============================================
# 2. 지원자 조회 API
# ============================================

@candidate_routes.route('/api/candidates', methods=['GET'])
def get_all_candidates():
    """
    모든 지원자 조회
    
    Query Params:
    - status: 상태 필터 (pending, screening, passed, rejected, interviewed)
    - limit: 최대 개수 (기본 50)
    - offset: 페이지네이션 오프셋
    
    Response:
    {
        "success": true,
        "total": 100,
        "candidates": [...]
    }
    """
    try:
        status = request.args.get('status')
        limit = int(request.args.get('limit', 50))
        offset = int(request.args.get('offset', 0))
        
        conn = get_connection()
        cur = conn.cursor()
        
        # WHERE 절 구성
        where_clause = ""
        params = []
        if status:
            where_clause = "WHERE status = %s"
            params.append(status)
        
        # 총 개수
        cur.execute(f"SELECT COUNT(*) FROM interview.candidates {where_clause}", params)
        total = cur.fetchone()[0]
        
        # 지원자 조회 + 포트폴리오 유무 체크 (LEFT JOIN)
        query = f"""
            SELECT 
                c.session_id, 
                c.name, 
                c.status, 
                c.position,
                c.uploaded_at, 
                c.created_at, 
                c.report_path,
                EXISTS(
                    SELECT 1 FROM interview.files f 
                    WHERE f.session_id = c.session_id AND f.type = 'portfolio'
                ) as has_portfolio
            FROM interview.candidates c
            {where_clause}
            ORDER BY c.uploaded_at DESC
            LIMIT %s OFFSET %s
        """
        params.extend([limit, offset])
        
        cur.execute(query, params)
        rows = cur.fetchall()
        
        candidates = []
        for row in rows:
            candidates.append({
                'session_id': str(row[0]),
                'name': row[1],
                'status': row[2],
                'position': row[3],
                'uploaded_at': row[4].isoformat() if row[4] else None,
                'created_at': row[5].isoformat() if row[5] else None,
                'report_path': row[6],
                'has_portfolio': row[7]
            })
        
        cur.close()
        conn.close()
        
        return jsonify({
            "success": True,
            "total": total,
            "limit": limit,
            "offset": offset,
            "candidates": candidates
        }), 200
        
    except Exception as e:
        print(f"❌ [지원자 조회] 실패: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@candidate_routes.route('/api/candidates/<candidate_id>', methods=['GET'])
def get_candidate_detail(candidate_id):
    """
    지원자 상세 정보 조회
    """
    try:
        conn = get_connection()
        cur = conn.cursor()

        cur.execute("""
            SELECT candidate_id, anonymous_id, original_filename, file_path, status, 
                   uploaded_at, structured_data
            FROM interview.candidates
            WHERE candidate_id = %s
        """, (candidate_id,))
        
        row = cur.fetchone()
        
        if not row:
            return jsonify({"success": False, "error": "지원자를 찾을 수 없습니다."}), 404

        candidate = {
            'candidate_id': str(row[0]),
            'anonymous_id': row[1],
            'original_filename': row[2],
            'file_path': row[3],
            'status': row[4],
            'uploaded_at': row[5].isoformat(),
            'structured_data': row[6]
        }
        
        cur.close()
        conn.close()
        
        return jsonify({
            "success": True,
            "candidate": candidate
        }), 200
        
    except Exception as e:
        print(f"❌ [지원자 상세 조회] 실패: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


# ============================================
# 3. JD 업로드 및 관리 API
# ============================================

@candidate_routes.route('/api/jds/upload', methods=['POST'])
def upload_jd():
    """
    JD 파일 업로드 및 구조화
    
    Form Data:
    - file: JD 파일 (PDF, DOCX, TXT 등)
    - title: 포지션명 (선택)
    - company: 회사명 (선택)
    
    Response:
    {
        "success": true,
        "jd_id": "...",
        "title": "백엔드 개발자",
        "company": "테크 컴퍼니",
        "keywords": ["Python", "Django", "PostgreSQL", ...],
        "structured_data": {...}
    }
    """
    try:
        if 'file' not in request.files:
            return jsonify({"success": False, "error": "파일이 없습니다."}), 400
        
        file = request.files['file']
        if file.filename == '':
            return jsonify({"success": False, "error": "파일명이 없습니다."}), 400
        
        title = request.form.get('title', '')
        company = request.form.get('company', '')
        
        print(f"\n📄 [JD 업로드] 파일: {file.filename}")
        
        # 1️⃣ 임시 저장
        temp_dir = "temp_uploads"
        os.makedirs(temp_dir, exist_ok=True)
        temp_path = os.path.join(temp_dir, file.filename)
        file.save(temp_path)
        
        # 2️⃣ 텍스트 추출
        print(f"   1️⃣ 텍스트 추출 중...")
        jd_text = extract_text_from_file(temp_path)
        print(f"      ✅ {len(jd_text)}자 추출")
        
        # 3️⃣ JD 구조화 (LLM)
        print(f"   2️⃣ JD 구조화 중 (LLM)...")
        structured_jd_obj = structure_jd(jd_text)
        structured_jd = structured_jd_obj.model_dump() if hasattr(structured_jd_obj, 'model_dump') else structured_jd_obj.dict()
        print(f"      ✅ 구조화 완료")
        
        # 구조화된 데이터에서 title, company 추출 (없으면 사용자 입력값 사용)
        if not title:
            title = structured_jd.get('position', '포지션명 없음')
        if not company:
            company = structured_jd.get('company', '회사명 없음')
        
        # 4️⃣ 키워드 추출 (LLM)
        print(f"   3️⃣ 키워드 추출 중 (LLM)...")
        keywords = extract_jd_keywords(structured_jd)
        print(f"      ✅ {len(keywords)}개 키워드 추출: {keywords[:5]}...")
        
        # 5️⃣ 파일 저장
        jd_id = str(uuid.uuid4())
        _, ext = os.path.splitext(file.filename)
        new_filename = f"{jd_id}_jd{ext}"
        
        jd_folder = os.path.join("app", "uploads", "jds")
        os.makedirs(jd_folder, exist_ok=True)
        saved_path = os.path.join(jd_folder, new_filename)
        
        import shutil
        shutil.move(temp_path, saved_path)
        
        file_path = os.path.join("jds", new_filename).replace("\\", "/")
        
        # 6️⃣ DB 저장
        conn = get_connection()
        cur = conn.cursor()
        
        # structured_data에 keywords도 포함
        structured_jd['keywords'] = keywords
        
        cur.execute("""
            INSERT INTO interview.job_descriptions 
            (jd_id, title, company, file_path, structured_data, is_active)
            VALUES (%s, %s, %s, %s, %s, %s)
        """, (
            jd_id,
            title,
            company,
            file_path,
            json.dumps(structured_jd, ensure_ascii=False),
            True
        ))
        
        conn.commit()
        cur.close()
        conn.close()
        
        print(f"   ✅ JD 저장 완료: {jd_id}")
        
        return jsonify({
            "success": True,
            "jd_id": jd_id,
            "title": title,
            "company": company,
            "keywords": keywords,
            "structured_data": structured_jd
        }), 200
        
    except Exception as e:
        print(f"❌ [JD 업로드] 실패: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


def extract_jd_keywords(structured_jd: dict) -> list:
    """
    구조화된 JD에서 키워드 추출 (LLM 사용)
    
    Args:
        structured_jd: 구조화된 JD dict
    
    Returns:
        키워드 리스트
    """
    from openai import OpenAI
    from app.config.config import Config
    
    client = OpenAI(api_key=Config.OPENAI_API_KEY)
    
    prompt = f"""
아래 JD 정보에서 서류 전형에 사용할 핵심 키워드를 추출해주세요.

기술 스택: {structured_jd.get('tech_stack', [])}
필수 스킬: {structured_jd.get('requirements', {}).get('required_skills', [])}
우대 스킬: {structured_jd.get('requirements', {}).get('preferred_skills', [])}
주요 업무: {structured_jd.get('responsibilities', [])}

**키워드 추출 가이드:**
1. 구체적인 기술명 (예: Python, Django, React)
2. 프레임워크/라이브러리 (예: FastAPI, PostgreSQL)
3. 핵심 역량 키워드 (예: REST API, 마이크로서비스)
4. 중요 도메인 지식 (예: 결제 시스템, 추천 알고리즘)
5. 최대 15개 이내

출력 형식: JSON 배열로만 출력 (예: ["Python", "Django", "PostgreSQL"])
"""
    
    try:
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": "You are an expert HR assistant. Extract only the most important keywords from the job description for candidate screening."},
                {"role": "user", "content": prompt}
            ],
            temperature=0.3
        )
        
        content = response.choices[0].message.content.strip()
        
        # JSON 파싱
        if content.startswith('```'):
            content = content.split('```')[1]
            if content.startswith('json'):
                content = content[4:]
        
        keywords = json.loads(content)
        return keywords
        
    except Exception as e:
        print(f"⚠️ 키워드 추출 실패, 기본 키워드 사용: {e}")
        # 실패 시 기본 키워드 반환
        keywords = []
        keywords.extend(structured_jd.get('tech_stack', [])[:10])
        keywords.extend(structured_jd.get('requirements', {}).get('required_skills', [])[:5])
        return list(set(keywords))[:15]


# ============================================
# 4. 서류 전형 API (키워드 기반)
# ============================================

@candidate_routes.route('/api/screening/run', methods=['POST'])
def run_screening():
    """
    키워드 기반 서류 전형 실행
    
    Request Body:
    {
        "jd_id": "...",
        "keywords": ["Python", "Django", ...],  // 사용자 선택 키워드
        "top_n": 5  // 상위 N명 (기본 5)
    }
    
    Response:
    {
        "success": true,
        "jd_id": "...",
        "total_candidates": 50,
        "passed_count": 5,
        "results": [
            {
                "session_id": "...",
                "name": "지원자_A",
                "similarity_score": 0.85,
                "matched_keywords": ["Python", "Django"],
                "rank": 1
            }
        ]
    }
    """
    try:
        data = request.get_json()
        jd_id = data.get('jd_id')
        keywords = data.get('keywords', [])
        top_n = data.get('top_n', 5)
        
        if not jd_id:
            return jsonify({"success": False, "error": "jd_id가 필요합니다."}), 400
        
        if not keywords:
            return jsonify({"success": False, "error": "키워드를 선택해주세요."}), 400
        
        print(f"\n📋 [서류 전형] JD: {jd_id}, 키워드: {keywords}, Top {top_n}")
        
        # JD 조회
        conn = get_connection()
        cur = conn.cursor()
        
        cur.execute("""
            SELECT jd_id, title, company
            FROM interview.job_descriptions
            WHERE jd_id = %s
        """, (jd_id,))
        
        jd_row = cur.fetchone()
        
        if not jd_row:
            return jsonify({"success": False, "error": "JD를 찾을 수 없습니다."}), 404
        
        jd_title = jd_row[1]
        company = jd_row[2]
        
        # 키워드 기반 유사도 검색
        print(f"   1️⃣ 키워드 임베딩 생성 중...")
        keyword_text = " ".join(keywords)
        keyword_embedding = get_embeddings([keyword_text])[0]
        
        print(f"   2️⃣ 유사도 검색 중...")
        # rag.documents에서 유사도 검색 (이력서만)
        cur.execute("""
            WITH candidate_scores AS (
                SELECT 
                    d.session_id,
                    AVG(1 - (d.embedding <=> %s::vector)) AS avg_similarity
                FROM rag.documents d
                WHERE d.doc_type = 'resume'
                GROUP BY d.session_id
            )
            SELECT 
                cs.session_id,
                c.name,
                cs.avg_similarity,
                c.status
            FROM candidate_scores cs
            JOIN interview.candidates c ON cs.session_id = c.session_id
            ORDER BY cs.avg_similarity DESC
            LIMIT %s
        """, (keyword_embedding, top_n))
        
        rows = cur.fetchall()
        
        print(f"   ✅ Top {len(rows)}명 선발 완료")
        
        results = []
        for idx, row in enumerate(rows, 1):
            session_id = str(row[0])
            name = row[1]
            similarity = float(row[2])
            
            # 매칭된 키워드 찾기 (실제로는 content에서 검색)
            cur.execute("""
                SELECT DISTINCT content
                FROM rag.documents
                WHERE session_id = %s AND doc_type = 'resume'
                LIMIT 5
            """, (session_id,))
            
            contents = [r[0] for r in cur.fetchall()]
            full_text = " ".join(contents).lower()
            
            matched_keywords = [kw for kw in keywords if kw.lower() in full_text]
            
            results.append({
                "rank": idx,
                "session_id": session_id,
                "name": name,
                "similarity_score": round(similarity * 100, 2),
                "matched_keywords": matched_keywords,
                "match_rate": round(len(matched_keywords) / len(keywords) * 100, 1) if keywords else 0
            })
        
        cur.close()
        conn.close()
        
        return jsonify({
            "success": True,
            "jd_id": jd_id,
            "jd_title": jd_title,
            "company": company,
            "keywords": keywords,
            "total_candidates": len(results),
            "passed_count": len(results),
            "results": results
        }), 200
        
    except Exception as e:
        print(f"❌ [서류 전형] 실패: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


@candidate_routes.route('/api/screening/pass', methods=['POST'])
def pass_screening_candidates():
    """
    서류 전형 합격 처리
    
    Request Body:
    {
        "session_ids": ["uuid1", "uuid2", ...],
        "jd_id": "...",
        "action": "pass" | "reject"  // 합격 또는 불합격
    }
    
    Response:
    {
        "success": true,
        "updated_count": 5,
        "status": "screening_passed"
    }
    """
    try:
        data = request.get_json()
        session_ids = data.get('session_ids', [])
        jd_id = data.get('jd_id')
        action = data.get('action', 'pass')
        
        if not session_ids:
            return jsonify({"success": False, "error": "session_ids가 필요합니다."}), 400
        
        # 상태 결정
        new_status = 'screening_passed' if action == 'pass' else 'screening_rejected'
        
        print(f"\n✅ [서류전형 상태 업데이트] {len(session_ids)}명 → {new_status}")
        
        conn = get_connection()
        cur = conn.cursor()
        
        # 상태 업데이트
        placeholders = ','.join(['%s'] * len(session_ids))
        query = f"""
            UPDATE interview.candidates
            SET status = %s, updated_at = NOW()
            WHERE session_id IN ({placeholders})
        """
        
        cur.execute(query, [new_status] + session_ids)
        updated_count = cur.rowcount
        
        conn.commit()
        cur.close()
        conn.close()
        
        print(f"   ✅ {updated_count}명 상태 업데이트 완료")
        
        return jsonify({
            "success": True,
            "updated_count": updated_count,
            "status": new_status,
            "session_ids": session_ids
        }), 200
        
    except Exception as e:
        print(f"❌ [서류전형 상태 업데이트] 실패: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


@candidate_routes.route('/api/screening/create-interviews', methods=['POST'])
def create_interviews_from_screening():
    """
    서류전형 합격자들의 면접 세션 일괄 생성
    
    Request Body:
    {
        "session_ids": ["uuid1", "uuid2", ...],
        "jd_id": "...",
        "jd_title": "백엔드 개발자",
        "company": "테크 컴퍼니"
    }
    
    Response:
    {
        "success": true,
        "created_count": 5,
        "interviews": [
            {"session_id": "...", "name": "...", "status": "interview_ready"},
            ...
        ]
    }
    """
    try:
        data = request.get_json()
        session_ids = data.get('session_ids', [])
        jd_id = data.get('jd_id')
        jd_title = data.get('jd_title', '')
        company = data.get('company', '')
        
        if not session_ids:
            return jsonify({"success": False, "error": "session_ids가 필요합니다."}), 400
        
        print(f"\n🎬 [면접 세션 일괄 생성] {len(session_ids)}명")
        
        conn = get_connection()
        cur = conn.cursor()
        
        created_interviews = []
        
        for session_id in session_ids:
            # 지원자 정보 조회
            cur.execute("""
                SELECT session_id, name, status
                FROM interview.candidates
                WHERE session_id = %s
            """, (session_id,))
            
            row = cur.fetchone()
            if not row:
                print(f"   ⚠️ {session_id} 지원자를 찾을 수 없음")
                continue
            
            candidate_name = row[1]
            
            # 상태를 interview_ready로 변경
            cur.execute("""
                UPDATE interview.candidates
                SET status = 'interview_ready', updated_at = NOW()
                WHERE session_id = %s
            """, (session_id,))
            
            created_interviews.append({
                "session_id": session_id,
                "name": candidate_name,
                "status": "interview_ready",
                "jd_title": jd_title,
                "company": company
            })
            
            print(f"   ✅ {candidate_name} 면접 준비 완료")
        
        conn.commit()
        cur.close()
        conn.close()
        
        print(f"\n✅ 총 {len(created_interviews)}명 면접 세션 생성 완료")
        
        return jsonify({
            "success": True,
            "created_count": len(created_interviews),
            "interviews": created_interviews
        }), 200
        
    except Exception as e:
        print(f"❌ [면접 세션 생성] 실패: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


@candidate_routes.route('/api/screening/results', methods=['GET'])
def get_screening_results():
    """
    서류 전형 결과 조회
    
    Query Params:
    - jd_id: JD UUID (필수)
    - status: pending, passed, rejected
    """
    try:
        jd_id = request.args.get('jd_id')
        status = request.args.get('status')
        
        if not jd_id:
            return jsonify({"success": False, "error": "jd_id가 필요합니다."}), 400
        
        conn = get_connection()
        cur = conn.cursor()
        
        where_clause = "WHERE sr.jd_id = %s"
        params = [jd_id]
        
        if status:
            where_clause += " AND sr.screening_status = %s"
            params.append(status)
        
        query = f"""
            SELECT 
                sr.screening_id, sr.candidate_id, sr.total_score, sr.skill_match_score,
                sr.similarity_score, sr.matched_skills, sr.missing_skills, sr.screening_status,
                sr.screened_at,
                c.anonymous_id, c.original_filename, c.status AS candidate_status
            FROM rag.screening_results sr
            JOIN interview.candidates c ON sr.candidate_id = c.candidate_id
            {where_clause}
            ORDER BY sr.total_score DESC
        """
        
        cur.execute(query, params)
        rows = cur.fetchall()
        
        results = []
        for row in rows:
            results.append({
                'screening_id': str(row[0]),
                'candidate_id': str(row[1]),
                'total_score': row[2],
                'skill_match_score': row[3],
                'similarity_score': row[4],
                'matched_skills': row[5],
                'missing_skills': row[6],
                'screening_status': row[7],
                'screened_at': row[8].isoformat(),
                'anonymous_id': row[9],
                'original_filename': row[10],
                'candidate_status': row[11]
            })
        
        cur.close()
        conn.close()
        
        return jsonify({
            "success": True,
            "jd_id": jd_id,
            "total": len(results),
            "results": results
        }), 200
        
    except Exception as e:
        print(f"❌ [서류 전형 결과 조회] 실패: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


# ============================================
# 4. JD 관리 API
# ============================================

@candidate_routes.route('/api/jds', methods=['GET'])
def get_all_jds():
    """
    JD 목록 조회
    
    Query Params:
    - is_active: true | false (활성 상태 필터)
    """
    try:
        is_active = request.args.get('is_active')
        
        conn = get_connection()
        cur = conn.cursor()
        
        where_clause = ""
        params = []
        
        if is_active is not None:
            where_clause = "WHERE is_active = %s"
            params.append(is_active.lower() == 'true')
        
        query = f"""
            SELECT jd_id, title, company, is_active, created_at
            FROM interview.job_descriptions
            {where_clause}
            ORDER BY created_at DESC
        """
        
        cur.execute(query, params)
        rows = cur.fetchall()
        
        jds = []
        for row in rows:
            jds.append({
                'jd_id': str(row[0]),
                'title': row[1],
                'company': row[2],
                'is_active': row[3],
                'created_at': row[4].isoformat()
            })
        
        cur.close()
        conn.close()
        
        return jsonify({
            "success": True,
            "total": len(jds),
            "jds": jds
        }), 200
        
    except Exception as e:
        print(f"❌ [JD 목록 조회] 실패: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@candidate_routes.route('/api/jds/<jd_id>', methods=['GET'])
def get_jd_detail(jd_id):
    """JD 상세 조회"""
    try:
        conn = get_connection()
        cur = conn.cursor()
        
        cur.execute("""
            SELECT jd_id, title, company, jd_text, structured_data, is_active, created_at
            FROM rag.job_descriptions
            WHERE jd_id = %s
        """, (jd_id,))
        
        row = cur.fetchone()
        
        if not row:
            return jsonify({"success": False, "error": "JD를 찾을 수 없습니다."}), 404
        
        jd = {
            'jd_id': str(row[0]),
            'title': row[1],
            'company': row[2],
            'jd_text': row[3],
            'structured_data': row[4],
            'is_active': row[5],
            'created_at': row[6].isoformat()
        }
        
        cur.close()
        conn.close()
        
        return jsonify({
            "success": True,
            "jd": jd
        }), 200
        
    except Exception as e:
        print(f"❌ [JD 상세 조회] 실패: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


# ============================================================
# 파일 서빙 엔드포인트
# ============================================================

@candidate_routes.route('/uploads/<path:filename>', methods=['GET'])
def serve_uploaded_file(filename):
    """
    업로드된 파일 서빙 (PDF, 이미지 등)
    
    Args:
        filename: uploads/ 기준 상대 경로 (예: resumes/20251118/resume.pdf)
    
    Returns:
        파일 스트림 또는 404 에러
    """
    try:
        # app/uploads 경로 사용
        uploads_dir = os.path.join(os.getcwd(), 'app', 'uploads')
        return send_from_directory(uploads_dir, filename)
        
    except Exception as e:
        print(f"❌ [파일 서빙] 실패: {filename}, 에러: {e}")
        return jsonify({"success": False, "error": "파일을 찾을 수 없습니다"}), 404


@candidate_routes.route('/api/interview/files/<session_id>', methods=['GET'])
def get_candidate_files(session_id):
    """
    특정 지원자의 파일 리스트 조회
    
    Response:
    {
        "success": true,
        "files": [
            {"id": 1, "type": "resume", "original_filename": "홍길동_이력서.pdf", "file_path": "resumes/홍길동_이력서.pdf"},
            {"id": 2, "type": "portfolio", "original_filename": "홍길동_포트폴리오.pdf", "file_path": "portfolio/홍길동_포트폴리오.pdf"}
        ]
    }
    """
    try:
        conn = get_connection()
        cur = conn.cursor()
        
        cur.execute("""
            SELECT id, type, original_filename, file_path
            FROM interview.files
            WHERE session_id = %s
            ORDER BY type
        """, (session_id,))
        
        rows = cur.fetchall()
        
        files = []
        for row in rows:
            files.append({
                'id': row[0],
                'type': row[1],
                'original_filename': row[2],
                'file_path': row[3]
            })
        
        cur.close()
        conn.close()
        
        return jsonify({
            "success": True,
            "files": files
        }), 200
        
    except Exception as e:
        print(f"❌ [파일 리스트 조회] 실패: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


# ============================================================
# 새로운 이력서 풀 업로드 API (interview 스키마 사용)
# ============================================================

@candidate_routes.route('/api/interview/upload-resumes', methods=['POST'])
def upload_resumes_for_interview():
    """
    파일명 기반 이력서 일괄 업로드 (interview 스키마)
    
    Form Data:
    - files: 여러 파일 (multipart/form-data)
    OR
    JSON Body:
    - folder_path: 폴더 경로
    
    파일명 형식: {이름}_이력서.pdf, {이름}_포트폴리오.pdf
    
    Response:
    {
        "success": true,
        "total_candidates": 10,
        "with_portfolio": 7,
        "without_portfolio": 3,
        "invalid_count": 2,
        "candidates": [
            {
                "session_id": "...",
                "name": "홍길동",
                "files": {
                    "resume": {"file_id": 1, "filename": "홍길동_이력서.pdf"},
                    "portfolio": {"file_id": 2, "filename": "홍길동_포트폴리오.pdf"}
                },
                "chunks_count": 25
            }
        ],
        "invalid_files": [
            {"filename": "잘못된파일.pdf", "reason": "파일명 양식 불일치"}
        ]
    }
    """
    try:
        uploaded_files = []  # {"filename": "김성수_이력서.pdf", "file_obj": file}
        
        # 방법 1: Drag & Drop (multipart/form-data)
        if request.files:
            files = request.files.getlist('files')
            
            for file in files:
                if file.filename:
                    uploaded_files.append({
                        "filename": file.filename,
                        "file_obj": file
                    })
        
        # 방법 2: 폴더 경로 지정 (JSON) - 로컬 파일 시스템에서 읽기
        elif request.json:
            data = request.get_json()
            folder_path = data.get('folder_path')
            extensions = data.get('file_extensions', ['.pdf', '.docx', '.hwp', '.txt'])
            
            if not folder_path or not os.path.exists(folder_path):
                return jsonify({"success": False, "error": "폴더 경로가 유효하지 않습니다."}), 400
            
            for filename in os.listdir(folder_path):
                if any(filename.lower().endswith(ext) for ext in extensions):
                    full_path = os.path.join(folder_path, filename)
                    uploaded_files.append({
                        "filename": filename,
                        "file_path": full_path  # 로컬 파일은 경로 사용
                    })
        
        else:
            return jsonify({"success": False, "error": "files 또는 folder_path가 필요합니다."}), 400
        
        if not uploaded_files:
            return jsonify({"success": False, "error": "업로드할 파일이 없습니다."}), 400
        
        print(f"\n📁 [이력서 일괄 업로드] 총 {len(uploaded_files)}개 파일")
        
        # Step 1: 파일 그룹화
        valid_candidates, invalid_files = group_files_by_candidate_objects(uploaded_files)
        summary = get_candidate_summary(valid_candidates, invalid_files)
        
        print(f"   ✅ 유효한 지원자: {summary['total_candidates']}명")
        print(f"   📎 포트폴리오 포함: {summary['with_portfolio']}명")
        print(f"   ❌ 제외된 파일: {summary['invalid_count']}개")
        
        # Step 2: 각 지원자 처리
        results = []
        
        for name, files_dict in valid_candidates.items():
            try:
                candidate_data = process_candidate_for_interview(name, files_dict)
                results.append(candidate_data)
                print(f"   ✅ {name} 처리 완료 (session_id: {candidate_data['session_id']})")
            except Exception as e:
                print(f"   ❌ {name} 처리 실패: {e}")
                invalid_files.append({
                    "filename": f"{name} (전체)",
                    "reason": str(e)
                })
        
        return jsonify({
            "success": True,
            "total_candidates": len(results),
            "with_portfolio": summary['with_portfolio'],
            "without_portfolio": summary['without_portfolio'],
            "invalid_count": len(invalid_files),
            "candidates": results,
            "invalid_files": invalid_files
        }), 200
        
    except Exception as e:
        print(f"❌ [이력서 일괄 업로드] 실패: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


def process_candidate_for_interview(name: str, files_dict: Dict) -> Dict:
    """
    단일 지원자 처리 (interview 스키마)
    🔥 이력서 LLM 구조화 → interview.candidates 저장 → 파일별 임베딩
    
    Args:
        name: 지원자 이름
        files_dict: {
            "resume": {"filename": "...", "file_obj": <FileStorage> or "file_path": "..."},
            "portfolio": {...}
        }
    
    Returns:
        {
            "session_id": "...",
            "name": "홍길동",
            "files": {...},
            "chunks_count": 25
        }
    """
    conn = get_connection()
    cur = conn.cursor()
    
    try:
        # 1️⃣ 세션 생성 (interview.candidates 테이블)
        session_id = str(uuid.uuid4())
        
        cur.execute("""
            INSERT INTO interview.candidates (session_id, name, status)
            VALUES (%s, %s, %s)
        """, (session_id, name, 'pending'))
        
        print(f"      1️⃣ 세션 생성: {session_id}")
        
        # 2️⃣ 파일 처리
        file_results = {}
        total_chunks = 0
        
        for file_type, file_info in files_dict.items():
            if file_type == "_invalid":
                continue
            
            print(f"      2️⃣ {file_type} 처리 중...")
            
            # 파일 저장 (file_obj 또는 file_path 지원)
            original_filename = file_info["filename"]
            saved_path = save_file_to_interview_storage(file_info, session_id, file_type)
            
            # interview.files 테이블 삽입
            cur.execute("""
                INSERT INTO interview.files (session_id, type, original_filename, file_path)
                VALUES (%s, %s, %s, %s)
                RETURNING id
            """, (session_id, file_type, original_filename, saved_path))
            
            file_id = cur.fetchone()[0]
            print(f"         ✅ interview.files 저장 완료 (file_id: {file_id})")
            
            # 텍스트 추출 + 구조화 + 임베딩
            chunks_count = embed_file_for_interview(
                cur, session_id, file_id, file_info, file_type
            )
            
            total_chunks += chunks_count
            
            file_results[file_type] = {
                "file_id": file_id,
                "filename": original_filename,
                "chunks": chunks_count
            }
            
            print(f"         ✅ {file_type}: {chunks_count}개 청크")
        
        conn.commit()
        
        return {
            "session_id": session_id,
            "name": name,
            "files": file_results,
            "chunks_count": total_chunks
        }
        
    except Exception as e:
        conn.rollback()
        raise e
    
    finally:
        cur.close()
        conn.close()


def save_file_to_interview_storage(file_info: Dict, session_id: str, file_type: str) -> str:
    """
    파일을 app/uploads 폴더에 저장
    파일명을 {session_id}_{file_type}.확장자 형태로 변경
    
    Args:
        file_info: {"filename": "...", "file_obj": <FileStorage>} 또는 {"filename": "...", "file_path": "..."}
        session_id: 세션 ID
        file_type: "resume" | "portfolio"
    
    Returns:
        저장된 파일의 상대 경로 (예: "resumes/abc123_resume.pdf")
    """
    # app/uploads/resumes/ 또는 app/uploads/portfolio/
    folder_name = "resumes" if file_type == "resume" else "portfolio"
    upload_dir = os.path.join("app", "uploads", folder_name)
    os.makedirs(upload_dir, exist_ok=True)
    
    # 원본 파일명에서 확장자 추출
    original_filename = file_info["filename"]
    _, ext = os.path.splitext(original_filename)
    
    # 새로운 파일명: {session_id}_{file_type}.확장자
    new_filename = f"{session_id}_{file_type}{ext}"
    dest_path = os.path.join(upload_dir, new_filename)
    
    # file_obj가 있으면 직접 저장, file_path가 있으면 복사
    if "file_obj" in file_info:
        # Drag & Drop으로 업로드된 파일
        file_info["file_obj"].save(dest_path)
    elif "file_path" in file_info:
        # 폴더에서 선택된 파일
        import shutil
        shutil.copy2(file_info["file_path"], dest_path)
    else:
        raise ValueError("file_info에 file_obj 또는 file_path가 필요합니다.")
    
    # 상대 경로 반환 (DB 저장용)
    return os.path.join(folder_name, new_filename).replace("\\", "/")


def embed_file_for_interview(cur, session_id: str, file_id: int, 
                             file_info: Dict, file_type: str) -> int:
    """
    파일 임베딩 및 rag.documents 테이블 저장
    🔥 LLM 구조화 → 시맨틱 청킹 → 임베딩
    
    rag.documents 테이블 구조:
    - id, session_id, doc_id, doc_type, file_name, chunk_index, content, embedding, created_at, metadata
    
    Args:
        cur: DB 커서
        session_id: 세션 ID (interview.candidates의 session_id)
        file_id: 파일 ID (interview.files의 id)
        file_info: {"filename": "...", "file_obj": <FileStorage>} 또는 {"filename": "...", "file_path": "..."}
        file_type: "resume" | "portfolio"
    
    Returns:
        생성된 청크 개수
    """
    # 파일 경로 얻기 (텍스트 추출용)
    if "file_path" in file_info:
        file_path = file_info["file_path"]
    else:
        # file_obj의 경우 이미 app/uploads에 저장되어 있음
        # 저장된 파일명은 {session_id}_{file_type}.확장자 형태
        folder_name = "resumes" if file_type == "resume" else "portfolio"
        original_filename = file_info["filename"]
        _, ext = os.path.splitext(original_filename)
        new_filename = f"{session_id}_{file_type}{ext}"
        file_path = os.path.join("app", "uploads", folder_name, new_filename)
    
    # 1️⃣ 텍스트 추출
    print(f"         1️⃣ 텍스트 추출 중...")
    text = extract_text_from_file(file_path)
    print(f"            ✅ {len(text)}자 추출")
    
    # 2️⃣ LLM 구조화 + 시맨틱 청킹 (이력서만)
    chunks_with_metadata = []
    
    if file_type == "resume":
        print(f"         2️⃣ 이력서 구조화 중 (LLM)...")
        structured_resume_obj = structure_resume(text)
        structured_resume = structured_resume_obj.model_dump() if hasattr(structured_resume_obj, 'model_dump') else structured_resume_obj.dict()
        print(f"            ✅ 구조화 완료")
        
        # 3️⃣ 시맨틱 청킹
        print(f"         3️⃣ 시맨틱 청킹 중...")
        from app.utils.schemas import StructuredResume
        from pydantic import parse_obj_as
        
        resume_obj = parse_obj_as(StructuredResume, structured_resume)
        chunks = chunk_structured_resume(resume_obj)
        chunks_with_metadata = chunks_to_text_with_metadata(chunks)
        print(f"            ✅ {len(chunks_with_metadata)}개 청크 생성")
        
    else:
        # 포트폴리오는 단순 청킹
        print(f"         2️⃣ 포트폴리오 청킹 중...")
        chunks = split_text(text, chunk_size=512)
        chunks_with_metadata = [{"content": chunk, "metadata": {"type": "portfolio"}} for chunk in chunks]
        print(f"            ✅ {len(chunks_with_metadata)}개 청크 생성")
    
    if not chunks_with_metadata:
        print(f"         ⚠️  청크 생성 실패 (텍스트가 비어있음)")
        return 0
    
    # 4️⃣ 임베딩 생성 및 rag.documents 테이블에 저장
    print(f"         4️⃣ 임베딩 생성 및 rag.documents 저장 중...")
    doc_id = str(uuid.uuid4())
    filename = file_info["filename"]
    
    try:
        # chunks_with_metadata는 List[tuple[str, dict]] 형태
        # 배치로 임베딩 생성 (성능 최적화)
        contents = [chunk_tuple[0] for chunk_tuple in chunks_with_metadata]  # 튜플의 첫 번째 요소가 content
        print(f"            📊 {len(contents)}개 청크 임베딩 생성 중...")
        embeddings = get_embeddings(contents)
        print(f"            ✅ 임베딩 생성 완료 (타입: {type(embeddings)})")
        
        # embeddings가 리스트인지 확인
        if not isinstance(embeddings, list):
            print(f"            ⚠️ embeddings 타입 오류: {type(embeddings)}")
            embeddings = [embeddings] if embeddings is not None else []
        
        for idx, (chunk_tuple, embedding) in enumerate(zip(chunks_with_metadata, embeddings)):
            content = chunk_tuple[0]  # 튜플의 첫 번째 요소
            metadata = chunk_tuple[1]  # 튜플의 두 번째 요소
            metadata["file_type"] = file_type
            metadata["file_id"] = file_id
            
            # rag.documents 테이블에 저장
            # 컬럼: session_id, doc_id, doc_type, file_name, chunk_index, content, embedding, metadata
            cur.execute("""
                INSERT INTO rag.documents 
                (session_id, doc_id, doc_type, file_name, chunk_index, content, embedding, metadata)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                session_id,
                doc_id,
                file_type,  # doc_type: "resume" or "portfolio"
                filename,   # file_name: 원본 파일명
                idx,        # chunk_index: 청크 순서
                content,    # content: 구조화된 텍스트
                embedding,  # embedding: 벡터
                json.dumps(metadata)  # metadata: JSONB
            ))
    except Exception as e:
        print(f"            ❌ 임베딩 저장 실패: {e}")
        import traceback
        traceback.print_exc()
        raise
    
    print(f"            ✅ rag.documents 저장 완료: {len(chunks_with_metadata)}개 청크")
    
    return len(chunks_with_metadata)

