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
        "candidate_id": "...",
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
        candidate_id = data.get('candidate_id')
        jd_id = data.get('jd_id')
        num_questions = data.get('num_questions', 8)
        num_metrics = data.get('num_metrics', 10)
        
        if not candidate_id or not jd_id:
            return jsonify({"success": False, "error": "candidate_id와 jd_id가 필요합니다."}), 400
        
        # 1️⃣ 지원자 및 JD 정보 조회
        conn = get_connection()
        cur = conn.cursor()
        
        # 지원자 조회
        cur.execute("""
            SELECT candidate_id, anonymous_id, structured_data
            FROM rag.candidates
            WHERE candidate_id = %s
        """, (candidate_id,))
        
        candidate_row = cur.fetchone()
        if not candidate_row:
            return jsonify({"success": False, "error": "지원자를 찾을 수 없습니다."}), 404
        
        anonymous_id = candidate_row[1]
        structured_resume = candidate_row[2]
        
        # JD 조회
        cur.execute("""
            SELECT jd_id, title, structured_data
            FROM rag.job_descriptions
            WHERE jd_id = %s
        """, (jd_id,))
        
        jd_row = cur.fetchone()
        if not jd_row:
            return jsonify({"success": False, "error": "JD를 찾을 수 없습니다."}), 404
        
        jd_title = jd_row[1]
        structured_jd = jd_row[2]
        
        # 2️⃣ 세션 ID 생성
        session_id = str(uuid.uuid4())
        
        print(f"\n🎤 [면접 세션 생성] session_id={session_id}")
        print(f"   - 지원자: {anonymous_id} ({candidate_id})")
        print(f"   - JD: {jd_title} ({jd_id})")
        
        # 3️⃣ GLOBAL_STATE 설정 (QuestionAgent가 사용)
        GLOBAL_STATE.session_id = session_id
        GLOBAL_STATE.structured_resume = structured_resume
        GLOBAL_STATE.structured_jd = structured_jd
        GLOBAL_STATE.candidate_name = anonymous_id
        
        # 4️⃣ 질문 생성 (QuestionAgent 사용)
        agent = QuestionAgent()
        result = agent.generate_questions_and_metrics(
            query_text="면접 질문 생성",
            num_questions=num_questions,
            num_metrics=num_metrics,
            session_id=session_id  # RAG 검색에 사용 (candidate_id 기반)
        )
        
        questions = result.questions
        metrics = result.metrics
        
        # 5️⃣ DB 저장 (interview_sessions 테이블)
        cur.execute("""
            INSERT INTO rag.interview_sessions 
            (session_id, candidate_id, jd_id, status, questions, metrics, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
        """, (
            session_id,
            candidate_id,
            jd_id,
            'not_started',
            json.dumps(questions) if not isinstance(questions, str) else questions,  # JSONB
            json.dumps(metrics) if not isinstance(metrics, str) else metrics,     # JSONB
            datetime.now()
        ))
        
        conn.commit()
        cur.close()
        conn.close()
        
        print(f"   ✅ 면접 세션 생성 완료")
        
        return jsonify({
            "success": True,
            "session_id": session_id,
            "candidate_id": candidate_id,
            "anonymous_id": anonymous_id,
            "jd_id": jd_id,
            "jd_title": jd_title,
            "questions": questions,
            "metrics": metrics,
            "status": "not_started"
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
    면접 세션 목록 조회
    
    Query Params:
    - candidate_id: 지원자 UUID
    - jd_id: JD UUID
    - status: not_started, in_progress, completed, cancelled
    """
    try:
        candidate_id = request.args.get('candidate_id')
        jd_id = request.args.get('jd_id')
        status = request.args.get('status')
        
        conn = get_connection()
        cur = conn.cursor()
        
        where_clauses = []
        params = []
        
        if candidate_id:
            where_clauses.append("i_s.candidate_id = %s")
            params.append(candidate_id)
        
        if jd_id:
            where_clauses.append("i_s.jd_id = %s")
            params.append(jd_id)
        
        if status:
            where_clauses.append("i_s.status = %s")
            params.append(status)
        
        where_clause = " AND ".join(where_clauses) if where_clauses else "TRUE"
        
        query = f"""
            SELECT 
                i_s.session_id, i_s.candidate_id, i_s.jd_id, i_s.status, 
                i_s.questions, i_s.metrics, i_s.interview_date, 
                i_s.started_at, i_s.completed_at, i_s.created_at,
                c.anonymous_id, c.original_filename,
                jd.title AS jd_title
            FROM rag.interview_sessions i_s
            JOIN rag.candidates c ON i_s.candidate_id = c.candidate_id
            JOIN rag.job_descriptions jd ON i_s.jd_id = jd.jd_id
            WHERE {where_clause}
            ORDER BY i_s.created_at DESC
        """
        
        cur.execute(query, params)
        rows = cur.fetchall()
        
        sessions = []
        for row in rows:
            sessions.append({
                'session_id': str(row[0]),
                'candidate_id': str(row[1]),
                'jd_id': str(row[2]),
                'status': row[3],
                'questions': row[4],
                'metrics': row[5],
                'interview_date': row[6].isoformat() if row[6] else None,
                'started_at': row[7].isoformat() if row[7] else None,
                'completed_at': row[8].isoformat() if row[8] else None,
                'created_at': row[9].isoformat(),
                'anonymous_id': row[10],
                'original_filename': row[11],
                'jd_title': row[12]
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
    """면접 세션 상세 조회"""
    try:
        conn = get_connection()
        cur = conn.cursor()
        
        cur.execute("""
            SELECT 
                i_s.session_id, i_s.candidate_id, i_s.jd_id, i_s.status, 
                i_s.questions, i_s.metrics, i_s.interview_date, 
                i_s.started_at, i_s.completed_at, i_s.created_at,
                c.anonymous_id, c.original_filename, c.structured_data, c.file_path,
                jd.title AS jd_title, jd.company, jd.structured_data AS jd_structured_data, jd.file_path AS jd_file_path
            FROM rag.interview_sessions i_s
            JOIN rag.candidates c ON i_s.candidate_id = c.candidate_id
            JOIN rag.job_descriptions jd ON i_s.jd_id = jd.jd_id
            WHERE i_s.session_id = %s
        """, (session_id,))
        
        row = cur.fetchone()
        
        if not row:
            return jsonify({"success": False, "error": "세션을 찾을 수 없습니다."}), 404
        
        session = {
            'session_id': str(row[0]),
            'candidate_id': str(row[1]),
            'jd_id': str(row[2]),
            'status': row[3],
            'questions': row[4],
            'metrics': row[5],
            'interview_date': row[6].isoformat() if row[6] else None,
            'started_at': row[7].isoformat() if row[7] else None,
            'completed_at': row[8].isoformat() if row[8] else None,
            'created_at': row[9].isoformat(),
            'anonymous_id': row[10],
            'original_filename': row[11],
            'structured_resume': row[12],
            'candidate_file_path': row[13],
            'jd_title': row[14],
            'company': row[15],
            'jd_structured_data': row[16],
            'jd_file_path': row[17]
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
    면접 세션 상태 업데이트
    
    Request Body:
    {
        "status": "in_progress" | "completed" | "cancelled"
    }
    """
    try:
        data = request.get_json()
        status = data.get('status')
        
        if not status:
            return jsonify({"success": False, "error": "status가 필요합니다."}), 400
        
        conn = get_connection()
        cur = conn.cursor()
        
        # 상태에 따라 타임스탬프 업데이트
        if status == 'in_progress':
            cur.execute("""
                UPDATE rag.interview_sessions
                SET status = %s, started_at = %s, updated_at = %s
                WHERE session_id = %s
            """, (status, datetime.now(), datetime.now(), session_id))
        elif status == 'completed':
            cur.execute("""
                UPDATE rag.interview_sessions
                SET status = %s, completed_at = %s, updated_at = %s
                WHERE session_id = %s
            """, (status, datetime.now(), datetime.now(), session_id))
        else:
            cur.execute("""
                UPDATE rag.interview_sessions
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
    면접 리포트 저장
    
    Request Body:
    {
        "session_id": "...",
        "report_html": "<html>...</html>",
        "report_json": {...},
        "overall_score": 85.5,
        "technical_score": 90.0,
        "personality_score": 80.0,
        "evaluation_summary": "...",
        "strengths": "...",
        "weaknesses": "...",
        "recommendation": "hire" | "reject" | "pending"
    }
    """
    try:
        data = request.get_json()
        session_id = data.get('session_id')
        
        if not session_id:
            return jsonify({"success": False, "error": "session_id가 필요합니다."}), 400
        
        # 세션 정보 조회
        conn = get_connection()
        cur = conn.cursor()
        
        cur.execute("""
            SELECT candidate_id, jd_id
            FROM rag.interview_sessions
            WHERE session_id = %s
        """, (session_id,))
        
        session_row = cur.fetchone()
        if not session_row:
            return jsonify({"success": False, "error": "세션을 찾을 수 없습니다."}), 404
        
        candidate_id = session_row[0]
        jd_id = session_row[1]
        
        # 리포트 저장
        report_id = str(uuid.uuid4())
        
        cur.execute("""
            INSERT INTO rag.interview_reports 
            (report_id, session_id, candidate_id, jd_id, 
             report_html, report_json, overall_score, technical_score, personality_score,
             evaluation_summary, strengths, weaknesses, recommendation, generated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            report_id,
            session_id,
            candidate_id,
            jd_id,
            data.get('report_html'),
            data.get('report_json'),
            data.get('overall_score'),
            data.get('technical_score'),
            data.get('personality_score'),
            data.get('evaluation_summary'),
            data.get('strengths'),
            data.get('weaknesses'),
            data.get('recommendation'),
            datetime.now()
        ))
        
        # 세션 상태 업데이트
        cur.execute("""
            UPDATE rag.interview_sessions
            SET status = 'completed', completed_at = %s, updated_at = %s
            WHERE session_id = %s
        """, (datetime.now(), datetime.now(), session_id))
        
        conn.commit()
        cur.close()
        conn.close()
        
        print(f"✅ [리포트 저장] report_id={report_id}, session_id={session_id}")
        
        return jsonify({
            "success": True,
            "report_id": report_id,
            "session_id": session_id
        }), 200
        
    except Exception as e:
        print(f"❌ [리포트 저장] 실패: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


@interview_management_routes.route('/api/interview-reports', methods=['GET'])
def get_interview_reports():
    """
    면접 리포트 목록 조회
    
    Query Params:
    - candidate_id: 지원자 UUID
    - jd_id: JD UUID
    - recommendation: hire, reject, pending
    """
    try:
        candidate_id = request.args.get('candidate_id')
        jd_id = request.args.get('jd_id')
        recommendation = request.args.get('recommendation')
        
        conn = get_connection()
        cur = conn.cursor()
        
        where_clauses = []
        params = []
        
        if candidate_id:
            where_clauses.append("ir.candidate_id = %s")
            params.append(candidate_id)
        
        if jd_id:
            where_clauses.append("ir.jd_id = %s")
            params.append(jd_id)
        
        if recommendation:
            where_clauses.append("ir.recommendation = %s")
            params.append(recommendation)
        
        where_clause = " AND ".join(where_clauses) if where_clauses else "TRUE"
        
        query = f"""
            SELECT 
                ir.report_id, ir.session_id, ir.candidate_id, ir.jd_id,
                ir.overall_score, ir.technical_score, ir.personality_score,
                ir.evaluation_summary, ir.recommendation, ir.generated_at,
                c.anonymous_id, jd.title AS jd_title
            FROM rag.interview_reports ir
            JOIN rag.candidates c ON ir.candidate_id = c.candidate_id
            JOIN rag.job_descriptions jd ON ir.jd_id = jd.jd_id
            WHERE {where_clause}
            ORDER BY ir.generated_at DESC
        """
        
        cur.execute(query, params)
        rows = cur.fetchall()
        
        reports = []
        for row in rows:
            reports.append({
                'report_id': str(row[0]),
                'session_id': str(row[1]),
                'candidate_id': str(row[2]),
                'jd_id': str(row[3]),
                'overall_score': row[4],
                'technical_score': row[5],
                'personality_score': row[6],
                'evaluation_summary': row[7],
                'recommendation': row[8],
                'generated_at': row[9].isoformat(),
                'anonymous_id': row[10],
                'jd_title': row[11]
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


@interview_management_routes.route('/api/interview-reports/<report_id>', methods=['GET'])
def get_interview_report_detail(report_id):
    """면접 리포트 상세 조회"""
    try:
        conn = get_connection()
        cur = conn.cursor()
        
        cur.execute("""
            SELECT 
                ir.*,
                c.anonymous_id, c.original_filename,
                jd.title AS jd_title, jd.company
            FROM rag.interview_reports ir
            JOIN rag.candidates c ON ir.candidate_id = c.candidate_id
            JOIN rag.job_descriptions jd ON ir.jd_id = jd.jd_id
            WHERE ir.report_id = %s
        """, (report_id,))
        
        row = cur.fetchone()
        
        if not row:
            return jsonify({"success": False, "error": "리포트를 찾을 수 없습니다."}), 404
        
        report = {
            'report_id': str(row[0]),
            'session_id': str(row[1]),
            'candidate_id': str(row[2]),
            'jd_id': str(row[3]),
            'report_html': row[4],
            'report_json': row[5],
            'overall_score': row[6],
            'technical_score': row[7],
            'personality_score': row[8],
            'evaluation_summary': row[9],
            'strengths': row[10],
            'weaknesses': row[11],
            'recommendation': row[12],
            'generated_at': row[13].isoformat(),
            'generated_by': row[14],
            'notes': row[15],
            'created_at': row[16].isoformat(),
            'anonymous_id': row[17],
            'original_filename': row[18],
            'jd_title': row[19],
            'company': row[20]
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
