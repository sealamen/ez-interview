"""
서류 전형 에이전트
JD 기반으로 이력서 풀을 스크리닝하고 매칭 점수를 계산
"""

import os
import json
from typing import List, Dict, Any, Optional
from app.utils.rag_retriever import search_similar_chunks
from app.db.db_connection import get_connection


class ScreeningAgent:
    """
    JD 기반 이력서 스크리닝 에이전트
    """
    
    def __init__(self):
        pass
    
    def screen_candidates(
        self, 
        jd_id: str, 
        structured_jd: Dict[str, Any],
        top_n: int = 10,
        min_score: float = 50.0
    ) -> List[Dict[str, Any]]:
        """
        JD 기반으로 지원자 풀을 스크리닝
        
        Args:
            jd_id: JD UUID
            structured_jd: 구조화된 JD 데이터 (dict)
            top_n: 반환할 최대 지원자 수
            min_score: 최소 점수 (0~100)
            
        Returns:
            List[Dict]: 매칭 점수 기반 정렬된 지원자 리스트
        """
        print(f"\n📋 [ScreeningAgent] 서류 전형 시작")
        print(f"   - JD ID: {jd_id}")
        print(f"   - Top N: {top_n}")
        print(f"   - 최소 점수: {min_score}")
        
        # 1️⃣ 모든 지원자 조회
        candidates = self._get_all_candidates()
        print(f"   ✅ 총 {len(candidates)}명의 지원자 조회")
        
        if not candidates:
            print(f"   ⚠️  지원자가 없습니다!")
            return []
        
        # 2️⃣ JD에서 필수 기술 추출
        required_skills = self._extract_required_skills(structured_jd)
        print(f"   ✅ 필수 기술 추출: {len(required_skills)}개")
        print(f"      - {', '.join(required_skills[:10])}")
        
        # 3️⃣ 각 지원자별 매칭 점수 계산
        results = []
        for idx, candidate in enumerate(candidates, 1):
            print(f"\n   [{idx}/{len(candidates)}] {candidate['anonymous_id']} 평가 중...")
            
            score_data = self.calculate_match_score(
                candidate_id=candidate['candidate_id'],
                structured_resume=candidate['structured_data'],
                required_skills=required_skills,
                jd_id=jd_id
            )
            
            if score_data['total_score'] >= min_score:
                results.append({
                    'candidate_id': candidate['candidate_id'],
                    'anonymous_id': candidate['anonymous_id'],
                    'original_filename': candidate['original_filename'],
                    'uploaded_at': candidate['uploaded_at'],
                    **score_data
                })
                print(f"      ✅ 점수: {score_data['total_score']:.1f}점 (통과)")
            else:
                print(f"      ❌ 점수: {score_data['total_score']:.1f}점 (미달)")
        
        # 4️⃣ 점수 기반 정렬
        results.sort(key=lambda x: x['total_score'], reverse=True)
        
        print(f"\n✅ [ScreeningAgent] 서류 전형 완료")
        print(f"   - 통과 인원: {len(results)}명 (최소 {min_score}점 이상)")
        print(f"   - 반환 인원: {min(top_n, len(results))}명")
        
        return results[:top_n]
    
    def calculate_match_score(
        self,
        candidate_id: str,
        structured_resume: Dict[str, Any],
        required_skills: List[str],
        jd_id: str = None
    ) -> Dict[str, Any]:
        """
        지원자와 JD 간 매칭 점수 계산
        
        점수 구성:
        - 필수 기술 매칭: 60%
        - RAG 유사도: 30%
        - 경력 년수: 10%
        
        Args:
            candidate_id: 지원자 UUID
            structured_resume: 구조화된 이력서 (dict)
            required_skills: JD 필수 기술 리스트
            jd_id: JD UUID (옵션)
            
        Returns:
            Dict: 점수 정보 (total_score, skill_match_score, similarity_score, matched_skills, missing_skills)
        """
        
        # 1️⃣ 필수 기술 매칭 점수 (60점 만점)
        resume_skills = []
        if structured_resume and 'skills' in structured_resume:
            skills_dict = structured_resume['skills']
            if skills_dict:
                resume_skills.extend(skills_dict.get('technical', []))
                resume_skills.extend(skills_dict.get('languages', []))
                resume_skills.extend(skills_dict.get('frameworks', []))
                resume_skills.extend(skills_dict.get('tools', []))
        
        # 경력에서 기술 추출
        if structured_resume and 'experience' in structured_resume:
            for exp in structured_resume['experience']:
                if 'tech_stack' in exp:
                    resume_skills.extend(exp['tech_stack'])
        
        # 프로젝트에서 기술 추출
        if structured_resume and 'projects' in structured_resume:
            for proj in structured_resume['projects']:
                if 'tech_stack' in proj:
                    resume_skills.extend(proj['tech_stack'])
        
        # 중복 제거 및 소문자 변환
        resume_skills = list(set([s.lower() for s in resume_skills if s]))
        required_skills_lower = [s.lower() for s in required_skills if s]
        
        # 매칭된 기술
        matched_skills = list(set(resume_skills) & set(required_skills_lower))
        missing_skills = list(set(required_skills_lower) - set(resume_skills))
        
        # 매칭 비율 계산
        if required_skills_lower:
            skill_match_ratio = len(matched_skills) / len(required_skills_lower)
            skill_match_score = skill_match_ratio * 60  # 60점 만점
        else:
            skill_match_score = 60  # 필수 기술이 없으면 만점
        
        # 2️⃣ RAG 유사도 점수 (30점 만점)
        # JD 필수 기술을 쿼리로 사용하여 지원자 이력서 검색
        if required_skills:
            query = f"필수 기술: {', '.join(required_skills[:10])}"
            try:
                # candidate_id 기반 검색은 아직 미구현이므로 session_id 사용
                # TODO: RAG 검색에 candidate_id 필터 추가 필요
                matches = search_similar_chunks(
                    query=query,
                    session_id=None,  # 전체 검색
                    doc_type='resume',
                    top_k=5
                )
                
                if matches:
                    # 평균 유사도 계산 (0~1 범위)
                    avg_similarity = sum(chunk.get('score', 0) for chunk in matches) / len(matches)
                    similarity_score = avg_similarity * 30  # 30점 만점
                else:
                    similarity_score = 0
            except Exception as e:
                print(f"      ⚠️  RAG 검색 실패: {e}")
                similarity_score = 0
        else:
            similarity_score = 30  # 필수 기술이 없으면 만점
        
        # 3️⃣ 경력 년수 점수 (10점 만점)
        total_years = 0
        if structured_resume and 'experience' in structured_resume:
            for exp in structured_resume['experience']:
                years = exp.get('duration_years', 0)
                if years:
                    total_years += years
        
        # 5년 이상 경력 = 만점
        experience_score = min(total_years / 5, 1) * 10
        
        # 4️⃣ 총점 계산
        total_score = skill_match_score + similarity_score + experience_score
        
        return {
            'total_score': round(total_score, 2),
            'skill_match_score': round(skill_match_score, 2),
            'similarity_score': round(similarity_score, 2),
            'experience_score': round(experience_score, 2),
            'matched_skills': matched_skills,
            'missing_skills': missing_skills,
            'resume_skills_count': len(resume_skills),
            'required_skills_count': len(required_skills_lower)
        }
    
    def _get_all_candidates(self) -> List[Dict[str, Any]]:
        """모든 지원자 조회"""
        conn = get_connection()
        cur = conn.cursor()
        
        cur.execute("""
            SELECT candidate_id, anonymous_id, original_filename, uploaded_at, structured_data
            FROM rag.candidates
            WHERE status != 'rejected'
            ORDER BY uploaded_at DESC
        """)
        
        rows = cur.fetchall()
        candidates = []
        for row in rows:
            candidates.append({
                'candidate_id': row[0],
                'anonymous_id': row[1],
                'original_filename': row[2],
                'uploaded_at': row[3],
                'structured_data': row[4]  # JSONB
            })
        
        cur.close()
        conn.close()
        
        return candidates
    
    def _extract_required_skills(self, structured_jd: Dict[str, Any]) -> List[str]:
        """JD에서 필수 기술 추출"""
        skills = []
        
        if structured_jd:
            # 필수 기술
            if 'requirements' in structured_jd:
                req = structured_jd['requirements']
                if req and 'required_skills' in req:
                    skills.extend(req['required_skills'])
            
            # 기술 스택
            if 'tech_stack' in structured_jd:
                skills.extend(structured_jd['tech_stack'])
            
            # 우대 기술 (가중치 낮음)
            if 'requirements' in structured_jd:
                req = structured_jd['requirements']
                if req and 'preferred_skills' in req:
                    skills.extend(req['preferred_skills'])
        
        # 중복 제거
        return list(set(skills))
    
    def save_screening_results(
        self,
        jd_id: str,
        results: List[Dict[str, Any]],
        status: str = 'pending'
    ) -> List[str]:
        """
        서류 전형 결과를 DB에 저장
        
        Args:
            jd_id: JD UUID
            results: screen_candidates() 결과
            status: 서류 전형 상태 (pending, passed, rejected)
            
        Returns:
            List[str]: 생성된 screening_id 리스트
        """
        conn = get_connection()
        cur = conn.cursor()
        
        screening_ids = []
        
        for result in results:
            cur.execute("""
                INSERT INTO rag.screening_results 
                (candidate_id, jd_id, similarity_score, skill_match_score, total_score, 
                 matched_skills, missing_skills, screening_status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING screening_id
            """, (
                result['candidate_id'],
                jd_id,
                result['similarity_score'],
                result['skill_match_score'],
                result['total_score'],
                json.dumps(result['matched_skills']),  # list → JSON
                json.dumps(result['missing_skills']),   # list → JSON
                status
            ))
            
            screening_id = cur.fetchone()[0]
            screening_ids.append(str(screening_id))
        
        conn.commit()
        cur.close()
        conn.close()
        
        print(f"   ✅ 서류 전형 결과 {len(screening_ids)}건 저장 완료")
        
        return screening_ids
