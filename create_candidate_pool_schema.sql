-- ============================================
-- 이력서 풀 기능을 위한 DB 스키마
-- ============================================

-- 1. 지원자 관리 테이블
CREATE TABLE IF NOT EXISTS candidates (
    candidate_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    anonymous_id VARCHAR(20) NOT NULL,           -- "지원자_A3F2" (RAG에서 사용)
    original_filename VARCHAR(255) NOT NULL,      -- 원본 파일명
    file_path VARCHAR(500),                       -- 파일 경로 (옵션)
    uploaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    status VARCHAR(20) DEFAULT 'pending',         -- pending, screening, passed, rejected, interviewed
    resume_text TEXT,                             -- 원본 텍스트 (옵션)
    structured_data JSONB,                        -- 구조화된 이력서 (StructuredResume)
    notes TEXT,                                   -- 관리자 메모
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_candidates_status ON candidates(status);
CREATE INDEX idx_candidates_anonymous_id ON candidates(anonymous_id);
CREATE INDEX idx_candidates_uploaded_at ON candidates(uploaded_at DESC);


-- 2. JD 관리 테이블
CREATE TABLE IF NOT EXISTS job_descriptions (
    jd_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title VARCHAR(255) NOT NULL,                  -- 포지션명
    company VARCHAR(255),                          -- 회사명
    jd_text TEXT NOT NULL,                        -- 원본 JD 텍스트
    structured_data JSONB,                        -- 구조화된 JD (StructuredJD)
    is_active BOOLEAN DEFAULT true,               -- 활성 상태
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_jd_active ON job_descriptions(is_active);
CREATE INDEX idx_jd_created_at ON job_descriptions(created_at DESC);


-- 3. 서류 전형 결과 테이블
CREATE TABLE IF NOT EXISTS screening_results (
    screening_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    candidate_id UUID NOT NULL REFERENCES candidates(candidate_id) ON DELETE CASCADE,
    jd_id UUID NOT NULL REFERENCES job_descriptions(jd_id) ON DELETE CASCADE,
    similarity_score FLOAT,                       -- RAG 유사도 점수 (0~100)
    skill_match_score FLOAT,                      -- 기술 매칭 점수 (0~100)
    total_score FLOAT,                            -- 종합 점수 (0~100)
    matched_skills JSONB,                         -- 매칭된 기술 스택 []
    missing_skills JSONB,                         -- 부족한 기술 스택 []
    screening_status VARCHAR(20) DEFAULT 'pending', -- pending, passed, rejected
    screened_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    notes TEXT,                                   -- 서류 전형 메모
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_screening_candidate ON screening_results(candidate_id);
CREATE INDEX idx_screening_jd ON screening_results(jd_id);
CREATE INDEX idx_screening_status ON screening_results(screening_status);
CREATE INDEX idx_screening_score ON screening_results(total_score DESC);


-- 4. 면접 세션 테이블 (기존 session_id 개념 확장)
CREATE TABLE IF NOT EXISTS interview_sessions (
    session_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    candidate_id UUID NOT NULL REFERENCES candidates(candidate_id) ON DELETE CASCADE,
    jd_id UUID NOT NULL REFERENCES job_descriptions(jd_id) ON DELETE CASCADE,
    status VARCHAR(20) DEFAULT 'not_started',     -- not_started, in_progress, completed, cancelled
    questions JSONB,                              -- 생성된 질문 리스트
    metrics JSONB,                                -- 평가지표 리스트
    interview_date TIMESTAMP,                     -- 면접 예정/완료 일시
    started_at TIMESTAMP,                         -- 면접 시작 시각
    completed_at TIMESTAMP,                       -- 면접 완료 시각
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_interview_candidate ON interview_sessions(candidate_id);
CREATE INDEX idx_interview_jd ON interview_sessions(jd_id);
CREATE INDEX idx_interview_status ON interview_sessions(status);
CREATE INDEX idx_interview_date ON interview_sessions(interview_date);


-- 5. 면접 리포트 테이블
CREATE TABLE IF NOT EXISTS interview_reports (
    report_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id UUID NOT NULL REFERENCES interview_sessions(session_id) ON DELETE CASCADE,
    candidate_id UUID NOT NULL REFERENCES candidates(candidate_id) ON DELETE CASCADE,
    jd_id UUID NOT NULL REFERENCES job_descriptions(jd_id) ON DELETE CASCADE,
    
    -- 리포트 내용
    report_html TEXT,                             -- HTML 리포트
    report_json JSONB,                            -- JSON 리포트 (구조화된 데이터)
    
    -- 평가 결과
    overall_score FLOAT,                          -- 종합 점수 (0~100)
    technical_score FLOAT,                        -- 기술 점수
    personality_score FLOAT,                      -- 인성 점수
    evaluation_summary TEXT,                      -- 평가 요약
    strengths TEXT,                               -- 강점
    weaknesses TEXT,                              -- 약점
    recommendation VARCHAR(20),                   -- hire, reject, pending
    
    -- 메타데이터
    generated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    generated_by VARCHAR(100),                    -- 평가자 (옵션)
    notes TEXT,                                   -- 추가 메모
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_report_session ON interview_reports(session_id);
CREATE INDEX idx_report_candidate ON interview_reports(candidate_id);
CREATE INDEX idx_report_recommendation ON interview_reports(recommendation);
CREATE INDEX idx_report_overall_score ON interview_reports(overall_score DESC);


-- 6. RAG documents 테이블 확장 (candidate_id 추가)
-- 기존 테이블에 컬럼 추가
ALTER TABLE rag.documents 
ADD COLUMN IF NOT EXISTS candidate_id UUID REFERENCES candidates(candidate_id) ON DELETE CASCADE;

CREATE INDEX IF NOT EXISTS idx_rag_candidate ON rag.documents(candidate_id);


-- ============================================
-- 유용한 뷰 (View) 정의
-- ============================================

-- 지원자 현황 대시보드 뷰
CREATE OR REPLACE VIEW candidate_dashboard AS
SELECT 
    c.candidate_id,
    c.anonymous_id,
    c.original_filename,
    c.status AS candidate_status,
    c.uploaded_at,
    
    -- 서류 전형 결과
    sr.screening_id,
    sr.total_score AS screening_score,
    sr.screening_status,
    sr.screened_at,
    
    -- 면접 세션
    i_s.session_id,
    i_s.status AS interview_status,
    i_s.interview_date,
    
    -- 면접 리포트
    ir.report_id,
    ir.overall_score AS interview_score,
    ir.recommendation,
    ir.generated_at AS report_generated_at,
    
    -- JD 정보
    jd.jd_id,
    jd.title AS position_title,
    jd.company
    
FROM candidates c
LEFT JOIN screening_results sr ON c.candidate_id = sr.candidate_id
LEFT JOIN interview_sessions i_s ON c.candidate_id = i_s.candidate_id
LEFT JOIN interview_reports ir ON i_s.session_id = ir.session_id
LEFT JOIN job_descriptions jd ON sr.jd_id = jd.jd_id OR i_s.jd_id = jd.jd_id
ORDER BY c.uploaded_at DESC;


-- JD별 지원자 현황 뷰
CREATE OR REPLACE VIEW jd_candidate_summary AS
SELECT 
    jd.jd_id,
    jd.title AS position_title,
    jd.company,
    jd.is_active,
    
    COUNT(DISTINCT sr.candidate_id) AS total_applicants,
    COUNT(DISTINCT CASE WHEN sr.screening_status = 'passed' THEN sr.candidate_id END) AS passed_screening,
    COUNT(DISTINCT CASE WHEN i_s.status = 'completed' THEN i_s.candidate_id END) AS interviewed,
    COUNT(DISTINCT CASE WHEN ir.recommendation = 'hire' THEN ir.candidate_id END) AS recommended_hire,
    
    AVG(sr.total_score) AS avg_screening_score,
    AVG(ir.overall_score) AS avg_interview_score,
    
    jd.created_at
    
FROM job_descriptions jd
LEFT JOIN screening_results sr ON jd.jd_id = sr.jd_id
LEFT JOIN interview_sessions i_s ON jd.jd_id = i_s.jd_id
LEFT JOIN interview_reports ir ON jd.jd_id = ir.jd_id
GROUP BY jd.jd_id, jd.title, jd.company, jd.is_active, jd.created_at
ORDER BY jd.created_at DESC;


-- ============================================
-- 샘플 데이터 (테스트용)
-- ============================================

-- JD 샘플
INSERT INTO job_descriptions (title, company, jd_text, is_active)
VALUES 
    ('Backend 개발자', '주식회사 테스트', 'Python, Django, PostgreSQL 경험자 우대...', true)
ON CONFLICT DO NOTHING;


-- ============================================
-- 유틸리티 함수
-- ============================================

-- 후보자 상태 업데이트 함수
CREATE OR REPLACE FUNCTION update_candidate_status()
RETURNS TRIGGER AS $$
BEGIN
    -- 서류 전형 통과 시
    IF NEW.screening_status = 'passed' THEN
        UPDATE candidates 
        SET status = 'passed', updated_at = CURRENT_TIMESTAMP
        WHERE candidate_id = NEW.candidate_id;
    END IF;
    
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_update_candidate_status
AFTER INSERT OR UPDATE ON screening_results
FOR EACH ROW
EXECUTE FUNCTION update_candidate_status();


-- 면접 완료 시 후보자 상태 업데이트
CREATE OR REPLACE FUNCTION update_candidate_interview_status()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.status = 'completed' THEN
        UPDATE candidates 
        SET status = 'interviewed', updated_at = CURRENT_TIMESTAMP
        WHERE candidate_id = NEW.candidate_id;
    END IF;
    
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_update_candidate_interview_status
AFTER UPDATE ON interview_sessions
FOR EACH ROW
EXECUTE FUNCTION update_candidate_interview_status();
