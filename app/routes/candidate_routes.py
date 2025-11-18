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
from app.db.db_connection import get_connection
from app.utils.file_utils import extract_text_from_file, save_uploaded_file_to_storage
from app.utils.document_structurer import structure_resume, structure_jd
from app.utils.semantic_chunker import chunk_structured_resume, chunks_to_text_with_metadata
from app.utils.rag_indexer import insert_resume_jd_embeddings
from app.agents.screening_agent import ScreeningAgent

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
        
        # 임시 저장
        temp_dir = "temp_uploads"
        os.makedirs(temp_dir, exist_ok=True)
        temp_path = os.path.join(temp_dir, file.filename)
        file.save(temp_path)
        
        # 처리
        candidate_data = process_single_resume(temp_path, file.filename)
        
        # 임시 파일 삭제
        os.remove(temp_path)
        
        return jsonify({
            "success": True,
            **candidate_data
        }), 200
        
    except Exception as e:
        print(f"❌ [단일 업로드] 실패: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


def process_single_resume(file_path: str, filename: str) -> dict:
    """
    단일 이력서 파일 처리 (텍스트 추출 → 구조화 → 임베딩 → DB 저장)
    
    Returns:
        dict: 지원자 정보 (candidate_id, anonymous_id, ...)
    """
    # 1️⃣ 파일 저장
    print(f"   1️⃣ 파일 저장 중...")
    saved_file_path = save_uploaded_file_to_storage(file_path, filename, 'resumes')
    print(f"      ✅ 파일 저장: {saved_file_path}")
    
    # 2️⃣ 텍스트 추출
    print(f"   2️⃣ 텍스트 추출 중...")
    resume_text = extract_text_from_file(file_path)
    print(f"      ✅ {len(resume_text)}자 추출")
    
    # 3️⃣ 구조화
    print(f"   3️⃣ 이력서 구조화 중...")
    structured_resume_obj = structure_resume(resume_text)
    # Pydantic 객체 → dict 변환
    structured_resume = structured_resume_obj.model_dump() if hasattr(structured_resume_obj, 'model_dump') else structured_resume_obj.dict()
    print(f"      ✅ 구조화 완료")
    
    # 익명 ID 추출 (구조화 결과에서)
    anonymous_id = structured_resume.get('basic_info', {}).get('name', 'Unknown')
    if not anonymous_id or not anonymous_id.startswith('지원자_'):
        # 구조화 실패 시 임의 생성
        import hashlib
        anonymous_id = f"지원자_{hashlib.md5(filename.encode()).hexdigest()[:4].upper()}"
    
    # 4️⃣ DB 저장 (candidates 테이블 - file_path 포함)
    print(f"   4️⃣ DB 저장 중...")
    conn = get_connection()
    cur = conn.cursor()
    
    candidate_id = str(uuid.uuid4())
    
    cur.execute("""
        INSERT INTO rag.candidates 
        (candidate_id, anonymous_id, original_filename, file_path, structured_data, status)
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING candidate_id, uploaded_at
    """, (
        candidate_id,
        anonymous_id,
        filename,
        saved_file_path,  # 파일 경로 저장
        json.dumps(structured_resume),  # dict → JSON 문자열 변환
        'pending'
    ))
    
    result = cur.fetchone()
    print(f"      🔍 RETURNING 결과: {result}")
    
    if not result or len(result) < 2 or result[1] is None:
        print(f"      ⚠️  uploaded_at이 None입니다. datetime.now() 사용")
        uploaded_at = datetime.now()
    else:
        uploaded_at = result[1]
    
    conn.commit()
    cur.close()
    conn.close()
    
    print(f"      ✅ candidates 테이블 저장 완료: {candidate_id}")
    
    # 4️⃣ 시맨틱 청킹
    print(f"   4️⃣ 시맨틱 청킹 중...")
    from app.utils.schemas import StructuredResume
    from pydantic import parse_obj_as
    
    # dict → Pydantic 객체 변환
    resume_obj = parse_obj_as(StructuredResume, structured_resume)
    chunks = chunk_structured_resume(resume_obj)
    chunks_with_metadata = chunks_to_text_with_metadata(chunks)
    
    print(f"      ✅ {len(chunks_with_metadata)}개 청크 생성")
    
    # 5️⃣ 임베딩 및 RAG 저장
    print(f"   5️⃣ 임베딩 생성 및 RAG 저장 중...")
    
    # session_id는 임시로 candidate_id 사용
    doc_id = insert_resume_jd_embeddings(
        session_id=candidate_id,  # 임시
        file_name=filename,
        doc_type='resume',
        chunks_with_metadata=chunks_with_metadata
    )
    
    print(f"      ✅ RAG 임베딩 완료: doc_id={doc_id}")
    
    # 6️⃣ candidate_id 연결 (RAG documents 업데이트)
    conn = get_connection()
    cur = conn.cursor()
    
    cur.execute("""
        UPDATE rag.documents
        SET candidate_id = %s
        WHERE session_id = %s AND doc_type = 'resume'
    """, (candidate_id, candidate_id))
    
    conn.commit()
    cur.close()
    conn.close()
    
    print(f"      ✅ candidate_id 연결 완료")
    
    return {
        'candidate_id': candidate_id,
        'anonymous_id': anonymous_id,
        'original_filename': filename,
        'uploaded_at': uploaded_at.isoformat(),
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
        cur.execute(f"SELECT COUNT(*) FROM rag.candidates {where_clause}", params)
        total = cur.fetchone()[0]
        
        # 지원자 조회
        query = f"""
            SELECT candidate_id, anonymous_id, original_filename, status, uploaded_at, 
                   structured_data
            FROM rag.candidates
            {where_clause}
            ORDER BY uploaded_at DESC
            LIMIT %s OFFSET %s
        """
        params.extend([limit, offset])
        
        cur.execute(query, params)
        rows = cur.fetchall()
        
        candidates = []
        for row in rows:
            candidates.append({
                'candidate_id': str(row[0]),
                'anonymous_id': row[1],
                'original_filename': row[2],
                'status': row[3],
                'uploaded_at': row[4].isoformat(),
                'structured_data': row[5]  # JSONB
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
            FROM rag.candidates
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
# 3. 서류 전형 API
# ============================================

@candidate_routes.route('/api/screening/run', methods=['POST'])
def run_screening():
    """
    서류 전형 실행
    
    Request Body:
    {
        "jd_id": "...",
        "top_n": 10,
        "min_score": 50.0,
        "auto_pass": false  // true면 자동으로 passed 상태로 저장
    }
    
    Response:
    {
        "success": true,
        "jd_id": "...",
        "total_candidates": 50,
        "passed_count": 10,
        "results": [...]
    }
    """
    try:
        data = request.get_json()
        jd_id = data.get('jd_id')
        top_n = data.get('top_n', 10)
        min_score = data.get('min_score', 50.0)
        auto_pass = data.get('auto_pass', False)
        
        if not jd_id:
            return jsonify({"success": False, "error": "jd_id가 필요합니다."}), 400
        
        # JD 조회
        conn = get_connection()
        cur = conn.cursor()
        
        cur.execute("""
            SELECT jd_id, title, company, structured_data
            FROM rag.job_descriptions
            WHERE jd_id = %s
        """, (jd_id,))
        
        jd_row = cur.fetchone()
        
        if not jd_row:
            return jsonify({"success": False, "error": "JD를 찾을 수 없습니다."}), 404
        
        structured_jd = jd_row[3]
        
        cur.close()
        conn.close()
        
        # 서류 전형 실행
        agent = ScreeningAgent()
        results = agent.screen_candidates(
            jd_id=jd_id,
            structured_jd=structured_jd,
            top_n=top_n,
            min_score=min_score
        )
        
        # 결과 저장
        status = 'passed' if auto_pass else 'pending'
        screening_ids = agent.save_screening_results(jd_id, results, status)
        
        return jsonify({
            "success": True,
            "jd_id": jd_id,
            "jd_title": jd_row[1],
            "total_candidates": len(results),
            "passed_count": len(results),
            "min_score": min_score,
            "results": results,
            "screening_ids": screening_ids
        }), 200
        
    except Exception as e:
        print(f"❌ [서류 전형] 실패: {e}")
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
            JOIN rag.candidates c ON sr.candidate_id = c.candidate_id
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
            FROM rag.job_descriptions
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
        uploads_dir = os.path.join(os.getcwd(), 'uploads')
        return send_from_directory(uploads_dir, filename)
        
    except Exception as e:
        print(f"❌ [파일 서빙] 실패: {filename}, 에러: {e}")
        return jsonify({"success": False, "error": "파일을 찾을 수 없습니다"}), 404
