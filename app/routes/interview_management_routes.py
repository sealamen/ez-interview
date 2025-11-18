"""
면접 세션 및 리포트 관리 라우트
"""

from flask import Blueprint, request, jsonify
import uuid
import json
from datetime import datetime
from app.db.db_connection import get_connection
from app.agents.question_agent import QuestionAgent
from app.routes.state_routes import GLOBAL_STATE

interview_management_routes = Blueprint('interview_management_routes', __name__)


# ============================================
# 1. 면접 세션 생성
# ============================================

@interview_management_routes.route('/api/interview-sessions/create', methods=['POST'])
def create_interview_session():
    """
    지원자별 면접 세션 생성 및 질문 생성
    
    Request Body:
    {
        "session_id": "...",  # interview.candidates의 session_id
        "jd_id": "...",
        "num_questions": 8,
        "num_metrics": 10
    }
    
    Response:
    {
        "success": true,
        "session_id": "...",
        "questions": [...],
        "metrics": [...]
    }
    """
    try:
        data = request.get_json()
        session_id = data.get('session_id')
        jd_id = data.get('jd_id')
        num_questions = data.get('num_questions', 8)
        num_metrics = data.get('num_metrics', 10)
        
        if not session_id or not jd_id:
            return jsonify({"success": False, "error": "session_id와 jd_id가 필요합니다."}), 400
        
        # 1️⃣ 지원자 및 JD 정보 조회
        conn = get_connection()
        cur = conn.cursor()
        
        # 지원자 조회 (interview.candidates 테이블)
        cur.execute("""
            SELECT session_id, name, file_path
            FROM interview.candidates
            WHERE session_id = %s
        """, (session_id,))
        
        candidate_row = cur.fetchone()
        if not candidate_row:
            return jsonify({"success": False, "error": "지원자를 찾을 수 없습니다."}), 404
        
        candidate_name = candidate_row[1]
        
        # JD 조회 (interview.job_descriptions 테이블)
        cur.execute("""
            SELECT jd_id, title, structured_data
            FROM interview.job_descriptions
            WHERE jd_id = %s
        """, (jd_id,))
        
        jd_row = cur.fetchone()
        if not jd_row:
            return jsonify({"success": False, "error": "JD를 찾을 수 없습니다."}), 404
        
        jd_title = jd_row[1]
        structured_jd = jd_row[2]
        
        print(f"\n🎤 [면접 세션 생성] session_id={session_id}")
        print(f"   - 지원자: {candidate_name}")
        print(f"   - JD: {jd_title} ({jd_id})")
        
        # 2️⃣ GLOBAL_STATE 설정 (QuestionAgent가 사용)
        GLOBAL_STATE.session_id = session_id
        GLOBAL_STATE.structured_jd = structured_jd
        GLOBAL_STATE.candidate_name = candidate_name
        
        # 3️⃣ 질문 생성 (QuestionAgent 사용)
        agent = QuestionAgent()
        result = agent.generate_questions_and_metrics(
            query_text="면접 질문 생성",
            num_questions=num_questions,
            num_metrics=num_metrics,
            session_id=session_id
        )
        
        questions = result.questions
        metrics = result.metrics
        
        cur.close()
        conn.close()
        
        print(f"   ✅ 면접 세션 생성 완료")
        
        return jsonify({
            "success": True,
            "session_id": session_id,
            "candidate_name": candidate_name,
            "jd_id": jd_id,
            "jd_title": jd_title,
            "questions": questions,
            "metrics": metrics
        }), 200
        
    except Exception as e:
        print(f"❌ [면접 세션 생성] 실패: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


# ============================================
# 2. 면접 세션 조회
# ============================================

@interview_management_routes.route('/api/interview-sessions', methods=['GET'])
def get_interview_sessions():
    """
    면접 세션 목록 조회 (interview.candidates 기반)
    
    Query Params:
    - status: pending, passed, rejected, interviewed
    """
    try:
        status = request.args.get('status')
        
        conn = get_connection()
        cur = conn.cursor()
        
        where_clause = "c.status = %s" if status else "TRUE"
        params = [status] if status else []
        
        query = f"""
            SELECT 
                c.session_id, c.name, c.status, c.uploaded_at, c.created_at, c.report_path
            FROM interview.candidates c
            WHERE {where_clause}
            ORDER BY c.created_at DESC
        """
        
        cur.execute(query, params)
        rows = cur.fetchall()
        
        sessions = []
        for row in rows:
            sessions.append({
                'session_id': str(row[0]),
                'name': row[1],
                'status': row[2],
                'uploaded_at': row[3].isoformat() if row[3] else None,
                'created_at': row[4].isoformat() if row[4] else None,
                'report_path': row[5]
            })
        
        cur.close()
        conn.close()
        
        return jsonify({
            "success": True,
            "total": len(sessions),
            "sessions": sessions
        }), 200
        
    except Exception as e:
        print(f"❌ [면접 세션 조회] 실패: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@interview_management_routes.route('/api/interview-sessions/<session_id>', methods=['GET'])
def get_interview_session_detail(session_id):
    """면접 세션 상세 조회 (interview.candidates 기반)"""
    try:
        conn = get_connection()
        cur = conn.cursor()
        
        cur.execute("""
            SELECT 
                c.session_id, c.name, c.status, c.uploaded_at, c.created_at, c.report_path
            FROM interview.candidates c
            WHERE c.session_id = %s
        """, (session_id,))
        
        row = cur.fetchone()
        
        if not row:
            return jsonify({"success": False, "error": "세션을 찾을 수 없습니다."}), 404
        
        # 파일 목록 조회
        cur.execute("""
            SELECT id, type, original_filename, file_path
            FROM interview.files
            WHERE session_id = %s
        """, (session_id,))
        
        files = []
        for file_row in cur.fetchall():
            files.append({
                'id': file_row[0],
                'type': file_row[1],
                'original_filename': file_row[2],
                'file_path': file_row[3]
            })
        
        session = {
            'session_id': str(row[0]),
            'name': row[1],
            'status': row[2],
            'uploaded_at': row[3].isoformat() if row[3] else None,
            'created_at': row[4].isoformat() if row[4] else None,
            'report_path': row[5],
            'files': files
        }
        
        cur.close()
        conn.close()
        
        return jsonify({
            "success": True,
            "session": session
        }), 200
        
    except Exception as e:
        print(f"❌ [면접 세션 상세 조회] 실패: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@interview_management_routes.route('/api/interview-sessions/<session_id>/status', methods=['PUT'])
def update_interview_session_status(session_id):
    """
    면접 세션 상태 업데이트 (interview.candidates)
    
    Request Body:
    {
        "status": "pending" | "passed" | "rejected" | "interviewed"
    }
    """
    try:
        data = request.get_json()
        status = data.get('status')
        
        if not status:
            return jsonify({"success": False, "error": "status가 필요합니다."}), 400
        
        if status not in ['pending', 'passed', 'rejected', 'interviewed']:
            return jsonify({"success": False, "error": "유효하지 않은 status 값입니다."}), 400
        
        conn = get_connection()
        cur = conn.cursor()
        
        cur.execute("""
            UPDATE interview.candidates
            SET status = %s, updated_at = %s
            WHERE session_id = %s
        """, (status, datetime.now(), session_id))
        
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "success": True,
            "session_id": session_id,
            "status": status
        }), 200
        
    except Exception as e:
        print(f"❌ [세션 상태 업데이트] 실패: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


# ============================================
# 3. 면접 리포트 관리
# ============================================

@interview_management_routes.route('/api/interview-reports/save', methods=['POST'])
def save_interview_report():
    """
    면접 리포트 저장 (interview.candidates의 report_path 업데이트)
    
    Request Body:
    {
        "session_id": "...",
        "report_path": "..."
    }
    """
    try:
        data = request.get_json()
        session_id = data.get('session_id')
        report_path = data.get('report_path')
        
        if not session_id or not report_path:
            return jsonify({"success": False, "error": "session_id와 report_path가 필요합니다."}), 400
        
        conn = get_connection()
        cur = conn.cursor()
        
        # 세션 존재 확인
        cur.execute("""
            SELECT session_id FROM interview.candidates
            WHERE session_id = %s
        """, (session_id,))
        
        if not cur.fetchone():
            return jsonify({"success": False, "error": "세션을 찾을 수 없습니다."}), 404
        
        # report_path 업데이트 및 상태를 interviewed로 변경
        cur.execute("""
            UPDATE interview.candidates
            SET report_path = %s, status = 'interviewed', updated_at = %s
            WHERE session_id = %s
        """, (report_path, datetime.now(), session_id))
        
        conn.commit()
        cur.close()
        conn.close()
        
        print(f"✅ [리포트 저장] session_id={session_id}, report_path={report_path}")
        
        return jsonify({
            "success": True,
            "session_id": session_id,
            "report_path": report_path
        }), 200
        
    except Exception as e:
        print(f"❌ [리포트 저장] 실패: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


@interview_management_routes.route('/api/interview-reports', methods=['GET'])
def get_interview_reports():
    """
    면접 리포트 목록 조회 (interview.candidates에서 report_path가 있는 것만)
    
    Query Params:
    - status: interviewed (리포트가 있는 지원자만)
    """
    try:
        conn = get_connection()
        cur = conn.cursor()
        
        query = """
            SELECT 
                c.session_id, c.name, c.report_path,
                c.status, c.uploaded_at, c.updated_at
            FROM interview.candidates c
            WHERE c.report_path IS NOT NULL AND c.report_path != ''
            ORDER BY c.updated_at DESC
        """
        
        cur.execute(query)
        rows = cur.fetchall()
        
        reports = []
        for row in rows:
            reports.append({
                'session_id': str(row[0]),
                'name': row[1],
                'report_path': row[2],
                'status': row[3],
                'uploaded_at': row[4].isoformat() if row[4] else None,
                'updated_at': row[5].isoformat() if row[5] else None
            })
        
        cur.close()
        conn.close()
        
        return jsonify({
            "success": True,
            "total": len(reports),
            "reports": reports
        }), 200
        
    except Exception as e:
        print(f"❌ [리포트 목록 조회] 실패: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@interview_management_routes.route('/api/interview-reports/<session_id>', methods=['GET'])
def get_interview_report_detail(session_id):
    """면접 리포트 상세 조회 (session_id 기반)"""
    try:
        conn = get_connection()
        cur = conn.cursor()
        
        cur.execute("""
            SELECT 
                c.session_id, c.name, c.report_path,
                c.status, c.created_at, c.updated_at
            FROM interview.candidates c
            WHERE c.session_id = %s
        """, (session_id,))
        
        row = cur.fetchone()
        
        if not row:
            return jsonify({"success": False, "error": "리포트를 찾을 수 없습니다."}), 404
        
        if not row[2]:  # report_path가 없는 경우
            return jsonify({"success": False, "error": "리포트가 생성되지 않았습니다."}), 404
        
        report = {
            'session_id': str(row[0]),
            'name': row[1],
            'report_path': row[2],
            'status': row[3],
            'created_at': row[4].isoformat() if row[4] else None,
            'updated_at': row[5].isoformat() if row[5] else None
        }
        
        cur.close()
        conn.close()
        
        return jsonify({
            "success": True,
            "report": report
        }), 200
        
    except Exception as e:
        print(f"❌ [리포트 상세 조회] 실패: {e}")
        return jsonify({"success": False, "error": str(e)}), 500
