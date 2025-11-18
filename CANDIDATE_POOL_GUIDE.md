# 🎯 이력서 풀 기능 추가 완료

## 📋 개요

EZ Interview 시스템에 **이력서 풀 관리 및 서류 전형 기능**이 추가되었습니다.

기존의 단일 지원자 면접 시스템에서 → **다수의 지원자를 관리하고 자동으로 서류 전형을 진행하는 채용 관리 시스템**으로 확장되었습니다.

---

## 🎉 주요 기능

### 1️⃣ 이력서 일괄 임베딩
- 특정 폴더의 이력서 파일들을 자동으로 읽어서 DB에 임베딩
- 지원자별로 `candidates` 테이블에 저장
- RAG documents에 `candidate_id` 연결
- **개인정보 자동 익명화** (이름 → 지원자_HASH, 연락처 제거)

### 2️⃣ RAG 기반 서류 전형
- JD의 필수 기술과 지원자 이력서를 자동 매칭
- **매칭 점수 계산:**
  - 필수 기술 매칭: 60점
  - RAG 유사도: 30점
  - 경력 년수: 10점
- 상위 N명 자동 선별
- 매칭된 기술 / 부족한 기술 분석

### 3️⃣ 면접 세션 관리
- 서류 통과 지원자에 대해 면접 질문 자동 생성
- 세션별로 질문/평가지표 저장
- 면접 상태 추적 (not_started, in_progress, completed)

### 4️⃣ 면접 리포트 저장
- 면접 완료 후 HTML/JSON 리포트 저장
- 종합 점수, 기술/인성 점수 분리 관리
- 합격/불합격 추천 기록

### 5️⃣ 관리자 대시보드
- `/admin` 페이지에서 전체 프로세스 관리
- 5개 탭 구성:
  - 📁 이력서 업로드
  - 👥 지원자 관리
  - 📋 서류 전형
  - 🎤 면접 관리
  - 📊 리포트

---

## 📂 파일 구조 (신규/수정)

### 신규 파일

```
create_candidate_pool_schema.sql          # DB 스키마 (6개 테이블 + 뷰 + 트리거)
app/agents/screening_agent.py             # 서류 전형 에이전트
app/routes/candidate_routes.py            # 지원자 풀 관리 API
app/routes/interview_management_routes.py # 면접 세션/리포트 API
app/templates/admin/dashboard.html        # 관리자 대시보드 UI
CANDIDATE_POOL_GUIDE.md                   # 이 문서
```

### 수정된 파일

```
app/main.py                               # 신규 라우트 등록
app/utils/semantic_chunker.py            # 개인정보 익명화 추가
```

---

## 🗄️ DB 스키마

### 1. `candidates` (지원자 관리)
```sql
- candidate_id (UUID, PK)
- anonymous_id (VARCHAR)          -- "지원자_A3F2" (익명 ID)
- original_filename (VARCHAR)     -- 원본 파일명
- file_path (VARCHAR)             -- 파일 경로
- uploaded_at (TIMESTAMP)         -- 업로드 일시
- status (VARCHAR)                -- pending, screening, passed, rejected, interviewed
- resume_text (TEXT)              -- 원본 텍스트
- structured_data (JSONB)         -- 구조화된 이력서
- notes (TEXT)                    -- 관리자 메모
```

### 2. `job_descriptions` (JD 관리)
```sql
- jd_id (UUID, PK)
- title (VARCHAR)                 -- 포지션명
- company (VARCHAR)               -- 회사명
- jd_text (TEXT)                  -- 원본 JD
- structured_data (JSONB)         -- 구조화된 JD
- is_active (BOOLEAN)             -- 활성 상태
```

### 3. `screening_results` (서류 전형 결과)
```sql
- screening_id (UUID, PK)
- candidate_id (UUID, FK)
- jd_id (UUID, FK)
- similarity_score (FLOAT)        -- RAG 유사도 (0~30)
- skill_match_score (FLOAT)       -- 기술 매칭 (0~60)
- total_score (FLOAT)             -- 종합 점수 (0~100)
- matched_skills (JSONB)          -- 매칭된 기술
- missing_skills (JSONB)          -- 부족한 기술
- screening_status (VARCHAR)      -- pending, passed, rejected
```

### 4. `interview_sessions` (면접 세션)
```sql
- session_id (UUID, PK)
- candidate_id (UUID, FK)
- jd_id (UUID, FK)
- status (VARCHAR)                -- not_started, in_progress, completed, cancelled
- questions (JSONB)               -- 생성된 질문 리스트
- metrics (JSONB)                 -- 평가지표 리스트
- interview_date (TIMESTAMP)      -- 면접 예정/완료 일시
- started_at (TIMESTAMP)
- completed_at (TIMESTAMP)
```

### 5. `interview_reports` (면접 리포트)
```sql
- report_id (UUID, PK)
- session_id (UUID, FK)
- candidate_id (UUID, FK)
- jd_id (UUID, FK)
- report_html (TEXT)              -- HTML 리포트
- report_json (JSONB)             -- JSON 리포트
- overall_score (FLOAT)           -- 종합 점수
- technical_score (FLOAT)         -- 기술 점수
- personality_score (FLOAT)       -- 인성 점수
- evaluation_summary (TEXT)       -- 평가 요약
- strengths (TEXT)                -- 강점
- weaknesses (TEXT)               -- 약점
- recommendation (VARCHAR)        -- hire, reject, pending
```

### 6. `rag.documents` (확장)
```sql
ALTER TABLE rag.documents 
ADD COLUMN candidate_id UUID REFERENCES candidates(candidate_id);
```

---

## 🔧 API 엔드포인트

### 지원자 풀 관리 (`candidate_routes.py`)

| 메서드 | 엔드포인트 | 설명 |
|--------|-----------|------|
| POST | `/api/candidates/upload-folder` | 폴더 내 이력서 일괄 임베딩 |
| POST | `/api/candidates/upload-single` | 단일 이력서 업로드 |
| GET | `/api/candidates` | 전체 지원자 조회 |
| GET | `/api/candidates/<id>` | 지원자 상세 조회 |
| POST | `/api/screening/run` | 서류 전형 실행 |
| GET | `/api/screening/results` | 서류 전형 결과 조회 |
| GET | `/api/jds` | JD 목록 조회 |
| GET | `/api/jds/<id>` | JD 상세 조회 |

### 면접 관리 (`interview_management_routes.py`)

| 메서드 | 엔드포인트 | 설명 |
|--------|-----------|------|
| POST | `/api/interview-sessions/create` | 면접 세션 생성 (질문 자동 생성) |
| GET | `/api/interview-sessions` | 면접 세션 목록 조회 |
| GET | `/api/interview-sessions/<id>` | 면접 세션 상세 조회 |
| PUT | `/api/interview-sessions/<id>/status` | 면접 상태 업데이트 |
| POST | `/api/interview-reports/save` | 면접 리포트 저장 |
| GET | `/api/interview-reports` | 리포트 목록 조회 |
| GET | `/api/interview-reports/<id>` | 리포트 상세 조회 |

---

## 🚀 사용 방법

### 1. DB 스키마 생성

```bash
# PostgreSQL에 접속
psql -U your_user -d your_database

# 스키마 실행
\i create_candidate_pool_schema.sql
```

### 2. 관리자 대시보드 접속

```
http://localhost:5000/admin
```

### 3. 이력서 업로드

1. **📁 이력서 업로드** 탭 선택
2. 폴더 경로 입력 (예: `C:/resumes/`)
3. **📤 일괄 임베딩 시작** 버튼 클릭
4. 진행 상황 확인

### 4. 서류 전형

1. **📋 서류 전형** 탭 선택
2. JD 선택 (드롭다운)
3. 합격 인원 (Top N) 설정
4. 최소 점수 설정
5. **🚀 서류 전형 시작** 버튼 클릭
6. 결과 확인 (매칭 점수, 매칭된 기술 등)

### 5. 면접 질문 생성

1. 서류 전형 결과에서 **면접 생성** 버튼 클릭
2. 자동으로 8개 질문 + 10개 평가지표 생성
3. **🎤 면접 관리** 탭에서 확인

### 6. 면접 진행

1. **🎤 면접 관리** 탭에서 **면접 시작** 버튼 클릭
2. 기존 면접 페이지로 이동 (session_id 전달)
3. 면접 완료 후 리포트 자동 저장

### 7. 리포트 확인

1. **📊 리포트** 탭 선택
2. 저장된 리포트 목록 확인
3. **보기** 버튼으로 상세 리포트 열람

---

## 🔒 개인정보 보호 (Option 2: 익명화)

### 자동 익명화 처리

`semantic_chunker.py`의 `anonymize_personal_info()` 함수가 자동으로 실행됩니다:

```python
# 이름 익명화
"김철수" → "지원자_A3F2" (MD5 해시 기반)

# 연락처 제거
이메일: None
전화번호: None

# 기술 정보 유지
GitHub: github.com/chulsoo (유지)
LinkedIn: linkedin.com/chulsoo (유지)
```

### 익명화 로그

임베딩 시 터미널에 출력됩니다:

```
🔒 [개인정보 보호] 익명화 시작
   🔒 [익명화] 이름: '김철수' → '지원자_A3F2'
   🔒 [익명화] 이메일 제거: chulsoo@gma...
   🔒 [익명화] 전화번호 제거: 010-1234-5678
   ℹ️  [익명화] 유지된 정보: GitHub: github.com/chulsoo
✅ [개인정보 보호] 익명화 완료
```

---

## 📊 워크플로우 다이어그램

```
┌─────────────────────┐
│ 1. 이력서 업로드      │
│  - 폴더 지정          │
│  - 일괄 임베딩        │
│  - 개인정보 익명화     │
└──────┬──────────────┘
       │
       ▼
┌─────────────────────┐
│ 2. 서류 전형          │
│  - JD 선택           │
│  - RAG 매칭          │
│  - 점수 계산          │
│  - 상위 N명 선별      │
└──────┬──────────────┘
       │
       ▼
┌─────────────────────┐
│ 3. 면접 질문 생성     │
│  - QuestionAgent     │
│  - 8개 질문 생성      │
│  - 10개 평가지표      │
└──────┬──────────────┘
       │
       ▼
┌─────────────────────┐
│ 4. 면접 진행          │
│  - 기존 면접 페이지   │
│  - STT/TTS           │
│  - 실시간 평가        │
└──────┬──────────────┘
       │
       ▼
┌─────────────────────┐
│ 5. 리포트 저장        │
│  - HTML/JSON 저장    │
│  - 종합 점수          │
│  - 합격/불합격 추천   │
└─────────────────────┘
```

---

## 🎨 UI 스크린샷 설명

### 관리자 대시보드 (`/admin`)

**5개 탭 구성:**

1. **📁 이력서 업로드**
   - 폴더 경로 입력
   - 파일 확장자 설정
   - 진행 상황 표시 (프로그레스 바)
   - 성공/실패 결과 표시

2. **👥 지원자 관리**
   - 통계 카드 (총 지원자, 대기 중, 서류 통과, 면접 완료)
   - 지원자 테이블 (익명 ID, 파일명, 상태, 업로드 일시)
   - 상세 보기 버튼

3. **📋 서류 전형**
   - JD 선택 드롭다운
   - 합격 인원 설정
   - 최소 점수 설정
   - 결과 테이블 (순위, 종합 점수, 기술 매칭, 매칭된 기술)
   - 면접 생성 버튼

4. **🎤 면접 관리**
   - 면접 세션 테이블 (지원자, 포지션, 상태, 생성일)
   - 면접 시작 버튼

5. **📊 리포트**
   - 리포트 테이블 (지원자, 포지션, 종합 점수, 추천, 생성일)
   - 리포트 보기 버튼

---

## 🧪 테스트 시나리오

### 시나리오 1: 이력서 10개 일괄 업로드

```bash
# 1. 이력서 폴더 준비
C:/resumes/
  ├── candidate_01.pdf
  ├── candidate_02.docx
  └── ...

# 2. 관리자 페이지에서 업로드
http://localhost:5000/admin
→ 📁 이력서 업로드 탭
→ 폴더 경로: C:/resumes/
→ 📤 일괄 임베딩 시작

# 3. 결과 확인
✅ 성공: 10건
총 청크: 70개 (지원자당 평균 7개)
익명 ID: 지원자_A3F2, 지원자_B8E1, ...
```

### 시나리오 2: Backend 개발자 JD로 서류 전형

```bash
# 1. JD 준비 (job_descriptions 테이블에 미리 삽입)
INSERT INTO job_descriptions (title, company, jd_text, structured_data)
VALUES ('Backend 개발자', 'A사', '...', {...});

# 2. 서류 전형 실행
http://localhost:5000/admin
→ 📋 서류 전형 탭
→ JD 선택: Backend 개발자 - A사
→ 합격 인원: 10명
→ 최소 점수: 60점
→ 🚀 서류 전형 시작

# 3. 결과 확인
통과 인원: 8명 (60점 이상)
1위: 지원자_A3F2 (87.5점)
  - 기술 매칭: 54/60
  - 매칭된 기술: Python, Django, PostgreSQL, Docker
  - 부족한 기술: Kubernetes
```

### 시나리오 3: 면접 진행 및 리포트 저장

```bash
# 1. 면접 세션 생성
→ 서류 전형 결과에서 "면접 생성" 버튼 클릭
→ 자동으로 8개 질문 생성

# 2. 면접 시작
→ 🎤 면접 관리 탭
→ "면접 시작" 버튼 클릭
→ /agents/interview-stream?session_id=xxx 페이지로 이동

# 3. 면접 완료 후 리포트 확인
→ 📊 리포트 탭
→ 종합 점수: 85.5점
→ 기술 점수: 90점
→ 인성 점수: 80점
→ 추천: hire
```

---

## ⚠️ 주의사항

### 1. RAG 검색 개선 필요

현재 `screening_agent.py`의 `calculate_match_score()`에서 RAG 검색 시 `candidate_id` 필터링이 제대로 작동하지 않습니다.

**현재 코드:**
```python
matches = search_similar_chunks(
    query=query,
    session_id=None,  # 전체 검색 (문제!)
    doc_type='resume',
    top_k=5
)
```

**개선 필요:**
```python
# rag_retriever.py에 candidate_id 필터 추가
def search_similar_chunks(..., candidate_id: str = None):
    if candidate_id:
        where_conditions.append("candidate_id = %s")
        params_list.append(candidate_id)
```

### 2. JD 등록 기능

현재 JD는 수동으로 DB에 삽입해야 합니다. UI에서 JD를 업로드하고 구조화하는 기능은 추후 추가 예정입니다.

**임시 방법:**
```sql
INSERT INTO job_descriptions (title, company, jd_text, structured_data, is_active)
VALUES ('Backend 개발자', 'A사', '...JD 텍스트...', '{"requirements": {...}}', true);
```

### 3. 면접 페이지 연동

현재 `startInterview(sessionId)` 함수는 `/agents/interview-stream?session_id=xxx`로 이동하지만, 해당 페이지가 `session_id`를 인식하도록 수정이 필요합니다.

**수정 필요:**
- `stream.html`에서 URL 파라미터로 `session_id` 읽기
- GLOBAL_STATE 초기화 시 `session_id` 기반으로 지원자 정보 로드

---

## 🚀 향후 개선 사항

### Phase 1 (필수)
- [ ] RAG 검색에 `candidate_id` 필터 추가
- [ ] JD 업로드 및 구조화 UI 추가
- [ ] 면접 페이지 `session_id` 연동

### Phase 2 (고도화)
- [ ] LLM 기반 적합도 평가 추가
- [ ] 스킬 임베딩 기반 유사도 계산
- [ ] 다단계 스크리닝 (1차: 하드 필터, 2차: RAG, 3차: LLM)
- [ ] 지원자 상세 페이지 구현
- [ ] 이메일 자동 발송 (합격/불합격 통지)

### Phase 3 (통계/분석)
- [ ] JD별 지원자 현황 대시보드
- [ ] 평균 점수, 합격률 통계
- [ ] 기술별 지원자 분포 차트
- [ ] 면접관별 평가 경향 분석

---

## 📞 문의

이력서 풀 기능 관련 문의사항은 개발팀에 연락 바랍니다.

**주요 파일:**
- DB: `create_candidate_pool_schema.sql`
- 서류 전형: `app/agents/screening_agent.py`
- API: `app/routes/candidate_routes.py`, `app/routes/interview_management_routes.py`
- UI: `app/templates/admin/dashboard.html`
