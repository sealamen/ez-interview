-- ============================================
-- 이력서 풀 기능을 위한 최소 스키마 (기존 테이블 활용)
-- ============================================

-- 1. 지원자 관리 테이블
CREATE TABLE IF NOT EXISTS rag.candidates (
    candidate_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    anonymous_id VARCHAR(20) NOT NULL UNIQUE,     -- "지원자_A3F2" (익명 ID)
    original_filename VARCHAR(255) NOT NULL,      -- 원본 파일명
    file_path VARCHAR(500),                       -- 이력서 파일 경로
    uploaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    status VARCHAR(20) DEFAULT 'pending',         -- pending, passed, rejected, interviewed
    structured_data JSONB,                        -- 구조화된 이력서 (StructuredResume)
    notes TEXT,                                   -- 관리자 메모
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_candidates_status ON rag.candidates(status);
CREATE INDEX idx_candidates_anonymous_id ON rag.candidates(anonymous_id);
CREATE INDEX idx_candidates_uploaded_at ON rag.candidates(uploaded_at DESC);

COMMENT ON TABLE rag.candidates IS '지원자 메타데이터 테이블 (RAG는 documents 테이블 사용)';
COMMENT ON COLUMN rag.candidates.candidate_id IS 'documents 테이블의 session_id로도 사용됨';


-- 2. JD 관리 테이블
CREATE TABLE IF NOT EXISTS rag.job_descriptions (
    jd_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title VARCHAR(255) NOT NULL,                  -- 포지션명
    company VARCHAR(255),                          -- 회사명
    file_path VARCHAR(500),                       -- JD 파일 경로
    structured_data JSONB,                        -- 구조화된 JD (StructuredJD)
    is_active BOOLEAN DEFAULT true,               -- 활성 상태
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_jd_active ON rag.job_descriptions(is_active);
CREATE INDEX idx_jd_created_at ON rag.job_descriptions(created_at DESC);

COMMENT ON TABLE rag.job_descriptions IS 'JD 메타데이터 테이블 (여러 면접에서 재사용 가능)';


-- 3. 서류 전형 결과 테이블
CREATE TABLE IF NOT EXISTS rag.screening_results (
    screening_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    candidate_id UUID NOT NULL REFERENCES rag.candidates(candidate_id) ON DELETE CASCADE,
    jd_id UUID NOT NULL REFERENCES rag.job_descriptions(jd_id) ON DELETE CASCADE,
    total_score FLOAT,                            -- 종합 점수 (0~100)
    skill_match_score FLOAT,                      -- 기술 매칭 점수 (0~60)
    similarity_score FLOAT,                       -- RAG 유사도 점수 (0~30)
    experience_score FLOAT,                       -- 경력 점수 (0~10)
    matched_skills JSONB,                         -- 매칭된 기술 스택 []
    missing_skills JSONB,                         -- 부족한 기술 스택 []
    screening_status VARCHAR(20) DEFAULT 'pending', -- pending, passed, rejected
    screened_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    notes TEXT,                                   -- 서류 전형 메모
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_screening_candidate ON rag.screening_results(candidate_id);
CREATE INDEX idx_screening_jd ON rag.screening_results(jd_id);
CREATE INDEX idx_screening_status ON rag.screening_results(screening_status);
CREATE INDEX idx_screening_score ON rag.screening_results(total_score DESC);

COMMENT ON TABLE rag.screening_results IS '서류 전형 결과 (RAG 매칭 점수)';


-- 4. 면접 세션 테이블
CREATE TABLE IF NOT EXISTS rag.interview_sessions (
    session_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    candidate_id UUID NOT NULL REFERENCES rag.candidates(candidate_id) ON DELETE CASCADE,
    jd_id UUID NOT NULL REFERENCES rag.job_descriptions(jd_id) ON DELETE CASCADE,
    status VARCHAR(20) DEFAULT 'not_started',     -- not_started, in_progress, completed, cancelled
    questions JSONB,                              -- 생성된 질문 리스트
    metrics JSONB,                                -- 평가지표 리스트
    interview_date TIMESTAMP,                     -- 면접 예정/완료 일시
    started_at TIMESTAMP,                         -- 면접 시작 시각
    completed_at TIMESTAMP,                       -- 면접 완료 시각
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_interview_candidate ON rag.interview_sessions(candidate_id);
CREATE INDEX idx_interview_jd ON rag.interview_sessions(jd_id);
CREATE INDEX idx_interview_status ON rag.interview_sessions(status);
CREATE INDEX idx_interview_date ON rag.interview_sessions(interview_date);

COMMENT ON TABLE rag.interview_sessions IS '면접 세션 관리 (기존 session_id 개념 확장)';


-- 5. 면접 리포트 테이블
CREATE TABLE IF NOT EXISTS rag.interview_reports (
    report_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id UUID NOT NULL REFERENCES rag.interview_sessions(session_id) ON DELETE CASCADE,
    candidate_id UUID NOT NULL REFERENCES rag.candidates(candidate_id) ON DELETE CASCADE,
    jd_id UUID NOT NULL REFERENCES rag.job_descriptions(jd_id) ON DELETE CASCADE,
    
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

CREATE INDEX idx_report_session ON rag.interview_reports(session_id);
CREATE INDEX idx_report_candidate ON rag.interview_reports(candidate_id);
CREATE INDEX idx_report_recommendation ON rag.interview_reports(recommendation);
CREATE INDEX idx_report_overall_score ON rag.interview_reports(overall_score DESC);

COMMENT ON TABLE rag.interview_reports IS '면접 리포트 저장 (평가 결과)';


-- 6. 기존 RAG documents 테이블 확장 (candidate_id 컬럼 추가)
-- 이미 존재하는 테이블이므로 ALTER TABLE 사용
ALTER TABLE rag.documents 
ADD COLUMN IF NOT EXISTS candidate_id UUID REFERENCES rag.candidates(candidate_id) ON DELETE CASCADE;

CREATE INDEX IF NOT EXISTS idx_rag_candidate ON rag.documents(candidate_id);

COMMENT ON COLUMN rag.documents.candidate_id IS '지원자 풀 기능용 (session_id와 동일 값 사용 가능)';


-- ============================================
-- 유용한 뷰 (View) 정의
-- ============================================

-- 지원자 현황 대시보드 뷰 (면접 정보 포함)
CREATE OR REPLACE VIEW rag.candidate_dashboard AS
SELECT 
    c.candidate_id,
    c.anonymous_id,
    c.original_filename,
    c.status AS candidate_status,
    c.uploaded_at,
    
    -- 서류 전형 결과 (최신 1건)
    sr.screening_id,
    sr.jd_id AS screening_jd_id,
    sr.total_score AS screening_score,
    sr.screening_status,
    sr.screened_at,
    
    -- 면접 세션 (최신 1건)
    i_s.session_id,
    i_s.status AS interview_status,
    i_s.interview_date,
    i_s.started_at AS interview_started_at,
    i_s.completed_at AS interview_completed_at,
    
    -- 면접 리포트 (최신 1건)
    ir.report_id,
    ir.overall_score AS interview_score,
    ir.recommendation,
    ir.generated_at AS report_generated_at,
    
    -- JD 정보
    COALESCE(jd_sr.title, jd_is.title) AS jd_title,
    COALESCE(jd_sr.company, jd_is.company) AS company,
    
    -- RAG 청크 개수
    (SELECT COUNT(*) FROM rag.documents WHERE candidate_id = c.candidate_id) AS chunks_count
    
FROM rag.candidates c
LEFT JOIN LATERAL (
    SELECT * FROM rag.screening_results 
    WHERE candidate_id = c.candidate_id 
    ORDER BY screened_at DESC 
    LIMIT 1
) sr ON true
LEFT JOIN LATERAL (
    SELECT * FROM rag.interview_sessions
    WHERE candidate_id = c.candidate_id
    ORDER BY created_at DESC
    LIMIT 1
) i_s ON true
LEFT JOIN LATERAL (
    SELECT * FROM rag.interview_reports
    WHERE candidate_id = c.candidate_id
    ORDER BY generated_at DESC
    LIMIT 1
) ir ON true
LEFT JOIN rag.job_descriptions jd_sr ON sr.jd_id = jd_sr.jd_id
LEFT JOIN rag.job_descriptions jd_is ON i_s.jd_id = jd_is.jd_id
ORDER BY c.uploaded_at DESC;

COMMENT ON VIEW rag.candidate_dashboard IS '지원자 현황 통합 조회 (서류전형 + 면접 + 리포트)';


-- JD별 지원자 현황 뷰 (면접 통계 포함)
CREATE OR REPLACE VIEW rag.jd_candidate_summary AS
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
    MAX(sr.total_score) AS max_screening_score,
    MIN(sr.total_score) AS min_screening_score,
    
    jd.created_at
    
FROM rag.job_descriptions jd
LEFT JOIN rag.screening_results sr ON jd.jd_id = sr.jd_id
LEFT JOIN rag.interview_sessions i_s ON jd.jd_id = i_s.jd_id
LEFT JOIN rag.interview_reports ir ON jd.jd_id = ir.jd_id
GROUP BY jd.jd_id, jd.title, jd.company, jd.is_active, jd.created_at
ORDER BY jd.created_at DESC;

COMMENT ON VIEW rag.jd_candidate_summary IS 'JD별 지원자 통계 (서류전형 + 면접)';


-- ============================================
-- 트리거 (자동 상태 업데이트)
-- ============================================

-- 서류 전형 통과 시 지원자 상태 자동 업데이트
CREATE OR REPLACE FUNCTION update_candidate_status_on_screening()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.screening_status = 'passed' THEN
        UPDATE rag.candidates 
        SET status = 'passed', updated_at = CURRENT_TIMESTAMP
        WHERE candidate_id = NEW.candidate_id;
    ELSIF NEW.screening_status = 'rejected' THEN
        UPDATE rag.candidates 
        SET status = 'rejected', updated_at = CURRENT_TIMESTAMP
        WHERE candidate_id = NEW.candidate_id;
    END IF;
    
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_update_candidate_status ON rag.screening_results;
CREATE TRIGGER trg_update_candidate_status
AFTER INSERT OR UPDATE ON rag.screening_results
FOR EACH ROW
EXECUTE FUNCTION update_candidate_status_on_screening();


-- 면접 완료 시 지원자 상태 자동 업데이트
CREATE OR REPLACE FUNCTION update_candidate_interview_status()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.status = 'completed' THEN
        UPDATE rag.candidates 
        SET status = 'interviewed', updated_at = CURRENT_TIMESTAMP
        WHERE candidate_id = NEW.candidate_id;
    END IF;
    
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_update_candidate_interview_status ON rag.interview_sessions;
CREATE TRIGGER trg_update_candidate_interview_status
AFTER UPDATE ON rag.interview_sessions
FOR EACH ROW
EXECUTE FUNCTION update_candidate_interview_status();


-- ============================================
-- 샘플 데이터 (테스트용)
-- ============================================

-- JD 샘플
INSERT INTO rag.job_descriptions (title, company, structured_data, is_active)
VALUES 
    ('Backend 개발자', '주식회사 테스트', 
     '{"requirements": {"required_skills": ["Python", "Django", "PostgreSQL"], "preferred_skills": ["Docker", "AWS"]}, "tech_stack": ["Python", "Django", "PostgreSQL"]}',
     true)
ON CONFLICT DO NOTHING;


-- ============================================
-- 유틸리티 쿼리
-- ============================================

-- 지원자 풀 통계 조회
COMMENT ON VIEW rag.candidate_dashboard IS '
사용 예시:
  SELECT * FROM rag.candidate_dashboard WHERE candidate_status = ''pending'';
  SELECT * FROM rag.candidate_dashboard WHERE screening_score > 70;
';

-- JD별 통계 조회
COMMENT ON VIEW rag.jd_candidate_summary IS '
사용 예시:
  SELECT * FROM rag.jd_candidate_summary WHERE is_active = true;
  SELECT * FROM rag.jd_candidate_summary ORDER BY total_applicants DESC;
';
