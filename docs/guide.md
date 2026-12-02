# [가이드] Organization 전역 AI PR 자동 리뷰 시스템 구축 및 연동 (Qodo Merge)

* **작성일**: 2026-07-22
* **마지막 수정**: 2026-12-02 — 큰 `/review` 요청에 작은 토큰 예산과 네이티브 청킹 적용
* **문서 목적**: Gemini Code Assist 서비스 중단에 따른 대체재로, 보유 중인 프론티어 LLM API(GLM/MiniMax)와 오픈소스 Qodo Merge(구 PR-Agent)를 결합하여 **Organization 내 모든 Repository에 AI PR 리뷰 시스템을 일괄 적용**하는 방법을 안내합니다.

---

## 1. 시스템 개요 및 아키텍처
개별 프로젝트 저장소마다 설정 파일을 심지 않고, **중앙 공용 저장소 단 1개**를 개설하여 조직 전체의 프롬프트 규칙과 GitHub Actions 워크플로우를 통합 관리합니다.

```text
[공용 저장소: pr-agent-settings]
  ├── .pr_agent.toml          <-- 전체 AI 모델 설정 (Xiaomi MiMo, 대체 GLM / MiniMax) 및 리뷰 규칙
  └── .github/workflows/
        └── global-review.yml <-- GitHub Repository Rulesets에 의해 조직 내 전역 실행
```

* **비용**: 인프라 비용 0원 (GitHub Actions 사용) + API 토큰 비용만 발생
* **특징**: 프롬프트나 모델을 변경할 때 중앙 저장소의 파일만 수정하면 조직 전체에 즉시 실시간 반영됩니다.
* **네트워크**: 지연 최소화를 위해 중국 내수용 주소(`bigmodel.cn`) 대신 글로벌 전용 엔드포인트 인프라(`api.xiaomimimo.com` / `api.z.ai` / `minimax.io`)를 적용합니다.

---

모델 호출의 기본 경과 시간 제한은 150초이고 MiMo Pro의 읽기·경과 시간 제한은 300초다. 기본 MiMo Flash가 시간 초과되면 같은 API 키를 사용하는 MiMo Pro로 전환한다. 두 모델 호출이 모두 실패하면 리뷰 워크플로도 실패한다.

`/review`는 청킹과 커버리지 표시가 모두 켜져 있을 때 호출당 계획 예산을 최대 10,000 토큰으로 낮춘다(`config.max_model_tokens`에 더 낮은 값이 있으면 유지). 전체 diff가 한 번에 들어가지 않으면 PR-Agent가 최대 3개 청크를 병렬 검토하고, 실패 청크만 폴백에서 재시도한다. 대상 저장소에서 3 미만으로 지정한 청크 한도는 유지하지만 3을 초과할 수는 없다. 예산 때문에 빠진 파일이나 축소된 패치는 리뷰 본문에 표시된다. 실제 변경 줄이 있지만 재구성 실패나 예산 초과 등으로 전송할 코드 패치가 하나도 없으면 모델 호출 없이 실패한다. 파일이 없거나 내용 변경 없는 이름 변경, 전체 파일 삭제만 있는 경우 등은 기존 방식으로 처리한다. 파일명이나 읽기 실패 안내만 들어 있는 청크는 모델에 보내지 않고 미검토로 처리한다. 폴백 후에도 실패한 청크가 있으면 필수 체크는 실패하며, 성공한 코드 청크가 있을 때만 부분 리뷰를 게시한다. `/describe`의 예산과 모델별 시간 제한은 바뀌지 않는다.

PR-Agent의 구조화된 `review` 출력은 GitHub Actions가 제공하는 현재 스텝의 `GITHUB_OUTPUT` 파일에만 기록한다. 상위 디렉터리나 다른 러너 파일은 컨테이너에 쓰기 가능하게 공유하지 않는다.

일부 파일에만 사용 가능한 패치가 없으면 다른 파일의 리뷰는 유지하되, 패치가 없는 파일을 본문과 구조화된 커버리지에 미검토로 명시한다. 이 경우 GitHub Actions의 `review` JSON에도 기존 리뷰 필드를 유지한 채 `coverage.files_not_reviewed`와 `coverage.files_partially_reviewed`를 함께 기록한다.

## 2. 사전 준비 사항 (Prerequisites)
작업을 시작하기 전 아래의 정보와 권한이 준비되어 있어야 합니다.
1. **GitHub Organization Owner(관리자) 권한**
2. **LLM API Key 및 글로벌 엔드포인트 정보**
   * **GLM (Zhipu AI)**: `https://api.z.ai/api/coding/paas/v4` (코딩 최적화 글로벌 엔드포인트)
   * **MiniMax**: `https://api.minimax.io` (글로벌 리전 API 엔드포인트)
   * **Xiaomi MiMo**: `https://api.xiaomimimo.com/v1` (OpenAI 호환 글로벌 엔드포인트 — 현재 사용 중)

---

## 3. 구축 단계별 프로세스

### 1단계: 중앙 공용 저장소 구성
1. GitHub Organization 내에 **`pr-agent-settings`**라는 이름의 Public 또는 Private 저장소를 생성합니다. (※ 저장소 명칭은 규칙이므로 대소문자 일치 필수)
2. 저장소 루트에 AI 모델 환경을 정의하는 `.pr_agent.toml` 파일을 생성하고 아래 내용을 작성합니다.

```toml
# .pr_agent.toml
[github_app]
# PR 생성/재오픈/수정 시 자동으로 실행할 기본 명령어
pr_commands = ["/review", "/describe"]

[config]
# 사용하려는 모델 코드 기입 — litellm 프로바이더 접두사 필수 (예: GLM은 zai/glm-5, OpenAI-호환 커스텀은 openai/<모델>)
# model = "zai/glm-5"
# model = "minimax/MiniMax-M3"
# 2026-11-02: pro가 큰 diff /review에서 14분+ 무응답 행(hang) → job cancelled 사례 발생(NDI#5).
# 응답 지연 리스크 회피를 위해 flash를 primary로, pro를 fallback으로 전환
model = "openai/mimo-v2.6-flash"

# fallback도 동일 프로바이더(Xiaomi MiMo) 사용 — GLOBAL_LLM_API_KEY가 Xiaomi 키이므로 타 프로바이더 fallback은 인증 불가
fallback_models = ["openai/mimo-v2.6-pro"]
retry_same_model_on_timeout = false
# 내부에 등록되지 않은 커스텀 모델(mimo-v2.6-pro 등)은 토큰 한계를 반드시 명시 — 미설정 시 예측이 즉시 실패함
custom_model_max_tokens = 131072
# 2026-11-02: 기본값 32000은 큰 PR에서 28k+ 전체 diff를 그대로 전송 → MiMo 게이트웨이에서
# /review 생성이 13분+ 행(hang), ai_timeout 미발동(read-timeout은 keep-alive로 리셋) → job cancelled (NDI#5, pro/flash 동일 재현).
# 공통 예산. 전역 워크플로의 /review는 청크·커버리지 표시가 켜져 있을 때만 10000으로 더 제한.
max_model_tokens = 16000
# 리뷰 출력 언어: 한국어
response_language = "ko"
# 전송 타임아웃과 워크플로의 모델별 경과 시간 제한을 같은 값으로 둔다.
ai_timeout = 150

[openai]
#api_base = "https://api.z.ai/api/coding/paas/v4"
#api_base = "https://api.minimax.io/v1"
api_base = "https://token-plan-sgp.xiaomimimo.com/v1"

[pr_reviewer]
# AI 리뷰어의 성격 설정 (주의: 섹션명은 pr_review가 아니라 pr_reviewer)
require_score_review = true
enable_large_pr_chunking = true
max_number_of_calls = 3
enable_review_coverage_footer = true
```

3. 이어서 `.github/workflows/global-review.yml` 경로에 워크플로우 파일을 생성하고 아래 코드를 작성합니다.

```yaml
name: Global AI PR Reviewer
on:
  pull_request:
    types: [opened, reopened, synchronize]

# 동일 PR 단위로 실행을 직렬화. cancel-in-progress는 반드시 false여야 함:
# true일 때 최신 run이 'cancelled'로 종료되면 status가 보고되지 않아
# 필수 체크가 "Expected — Waiting for status to be reported"로 영구 멈춤 (merge 블로킹)
concurrency:
  group: ${{ github.workflow }}-${{ github.repository }}-pr-${{ github.event.pull_request.number }}
  cancel-in-progress: false

jobs:
  pr_agent_job:
    runs-on: ubuntu-latest
    # 설명과 리뷰 각각 기본 모델·폴백 두 단계까지 실행한다. 리뷰 청크는 단계별 병렬 실행된다.
    timeout-minutes: 15
    permissions:
      issues: write
      pull-requests: write
      contents: read
    steps:
      - name: Run Qodo Merge (PR-Agent)
        shell: bash
        run: |
          cat > "$RUNNER_TEMP/pr-agent-deadline.py" <<'PYTHON'
          import asyncio
          import json
          import re
          import time
          from contextvars import ContextVar
          from functools import wraps

          import litellm
          from pr_agent.algo.ai_handlers.litellm_ai_handler import LiteLLMAIHandler
          from pr_agent.algo.token_budget import FallbackEligibleError
          from pr_agent.algo.types import EDIT_TYPE
          from pr_agent.config_loader import get_settings
          from pr_agent.servers.github_action_runner import main
          from pr_agent.tools import pr_reviewer

          PRReviewer = pr_reviewer.PRReviewer
          chat_completion = LiteLLMAIHandler.chat_completion
          transport = LiteLLMAIHandler._acompletion
          run_review = PRReviewer.run
          prepare_prediction = PRReviewer._prepare_prediction
          get_prediction = PRReviewer._get_prediction
          prepare_pr_review = PRReviewer._prepare_pr_review
          github_action_output = pr_reviewer.github_action_output
          omitted_patch_coverage = ContextVar("omitted_patch_coverage", default=None)
          changed_line = re.compile(r"(?m)^__new hunk__\n(?:[0-9]+ [^\n]*\n)*[0-9]+ \+|^__old hunk__\n(?: [^\n]*\n)*-")
          patch_hunk = re.compile(r"(?m)^@@ -\d")
          patch_unavailable = "No changed code patch was available in the /review request; no code was reviewed."

          def missing_changed_patch(file):
              return file.edit_type != EDIT_TYPE.DELETED and (
                  file.content_fetch_failed or (
                      ((file.num_plus_lines or 0) > 0 or (file.num_minus_lines or 0) > 0)
                      and not patch_hunk.search(file.patch or "")
                  )
              )

          def has_code_changes(files):
              return any(missing_changed_patch(file) or (
                  file.edit_type != EDIT_TYPE.DELETED and patch_hunk.search(file.patch or "")
              ) for file in files or ())

          @wraps(prepare_prediction)
          async def require_review_result(self, model):
              result = await prepare_prediction(self, model)
              # The pinned reviewer can skip before _get_prediction when patch reconstruction is empty.
              if not self.prediction and has_code_changes(await asyncio.to_thread(self.git_provider.get_diff_files)):
                  raise FallbackEligibleError(patch_unavailable)
              return result

          @wraps(get_prediction)
          async def require_reviewable_patch(self, model, patches_diff=None):
              diff = self.patches_diff if patches_diff is None else patches_diff
              if not changed_line.search(diff or ""):
                  # A notice-only chunk must never become a cached successful prediction.
                  if patches_diff is not None:
                      raise FallbackEligibleError("Review chunk contained no changed code; it was not sent to the model.")
                  if has_code_changes(await asyncio.to_thread(self.git_provider.get_diff_files)):
                      raise FallbackEligibleError(patch_unavailable)
              return await get_prediction(self, model, patches_diff)

          @wraps(github_action_output)
          def write_review_coverage(data, key):
              coverage = omitted_patch_coverage.get()
              if key == "review" and coverage is not None and isinstance(data, dict):
                  review = data.get(key)
                  if isinstance(review, dict) and review:
                      data = {**data, key: {**review, "coverage": coverage}}
              return github_action_output(data, key)

          @wraps(prepare_pr_review)
          def disclose_missing_patches(self):
              missing = [file.filename for file in self.git_provider.get_diff_files() or ()
                         if missing_changed_patch(file)]
              if not missing:
                  return prepare_pr_review(self)
              # Report the gap to native coverage and finding-state reconciliation, not to the model.
              self.remaining_files_list = list(dict.fromkeys([*missing, *self.remaining_files_list]))
              settings = get_settings()
              previous_footer = settings.pr_reviewer.enable_review_coverage_footer
              coverage_token = omitted_patch_coverage.set({
                  "files_not_reviewed": list(self.remaining_files_list),
                  "files_partially_reviewed": list(self.partial_files_list),
              })
              try:
                  settings.set("pr_reviewer.enable_review_coverage_footer", True)
                  review = prepare_pr_review(self)
              finally:
                  omitted_patch_coverage.reset(coverage_token)
                  settings.set("pr_reviewer.enable_review_coverage_footer", previous_footer)
              # The pinned footer attributes omissions solely to budget; some patches could not be reconstructed.
              before, marker, after = review.rpartition(
                  "\n⚠️ **Review coverage:** The following files were not included in this review because of the token budget:\n"
              )
              if not marker:
                  return review
              review = (before + "\n⚠️ **Review coverage:** The following files were not reviewed "
                        "(no usable patch or token budget exceeded):\n" + after)
              if self._pending_sink_output:
                  tool, payload, _ = self._pending_sink_output
                  self._pending_sink_output = (tool, payload, review)
              return review

          @wraps(run_review)
          async def run_bounded_review(self):
              settings = get_settings()
              reviewer = settings.pr_reviewer
              if not reviewer.enable_large_pr_chunking:
                  return await run_review(self)

              previous_budget = settings.config.max_model_tokens
              previous_errors = settings.config.propagate_tool_errors
              previous_calls = reviewer.max_number_of_calls
              try:
                  settings.set("pr_reviewer.max_number_of_calls", min(int(previous_calls), 3))
                  # Do not shrink the budget if a repository disabled coverage disclosure.
                  if reviewer.enable_review_coverage_footer:
                      budget = int(previous_budget or 0)
                      settings.set("config.max_model_tokens", min(budget, 10_000) if budget > 0 else 10_000)
                  # Once fallback is exhausted, a partial review must still fail the required check.
                  settings.set("config.propagate_tool_errors", True)
                  return await run_review(self)
              finally:
                  settings.set("config.max_model_tokens", previous_budget)
                  settings.set("config.propagate_tool_errors", previous_errors)
                  settings.set("pr_reviewer.max_number_of_calls", previous_calls)

          def model_deadline(model):
              return 300 if model == "openai/mimo-v2.6-pro" else 150

          @wraps(transport)
          async def measured_transport(self, *args, **kwargs):
              model = kwargs["model"]
              if model == "openai/mimo-v2.6-pro":
                  kwargs["timeout"] = model_deadline(model)
              try:
                  estimate = litellm.token_counter(model=model, messages=kwargs["messages"])
              except Exception:
                  estimate = None
              metrics = dict(model=model, estimated_input_tokens=estimate, outcome="error")
              start = time.monotonic()
              try:
                  response = await transport(self, *args, **kwargs)
                  metrics["outcome"] = "success"
                  usage = getattr(response, "usage", None)
                  for field in ("prompt_tokens", "completion_tokens", "total_tokens"):
                      metrics["actual_" + field] = getattr(usage, field, None)
                  return response
              except (asyncio.CancelledError, Exception) as exc:
                  metrics["outcome"] = "cancelled" if isinstance(exc, asyncio.CancelledError) else (
                      "timeout" if isinstance(exc, (TimeoutError, litellm.Timeout)) else "error")
                  raise
              finally:
                  metrics["elapsed_s"] = round(time.monotonic() - start, 3)
                  print("review_transport " + json.dumps(metrics), flush=True)

          @wraps(chat_completion)
          async def chat_with_deadline(self, model, *args, **kwargs):
              start = time.monotonic()
              outcome = "error"
              try:
                  async with asyncio.timeout(model_deadline(model)):
                      result = await chat_completion(self, model, *args, **kwargs)
                  outcome = "success"
                  return result
              except (TimeoutError, litellm.Timeout):
                  outcome = "timeout"
                  raise
              finally:
                  print("review_call " + json.dumps(dict(model=model, outcome=outcome,
                        elapsed_s=round(time.monotonic() - start, 3))), flush=True)

          LiteLLMAIHandler._acompletion = measured_transport
          LiteLLMAIHandler.chat_completion = chat_with_deadline
          PRReviewer.run = run_bounded_review
          PRReviewer._prepare_prediction = require_review_result
          PRReviewer._get_prediction = require_reviewable_patch
          PRReviewer._prepare_pr_review = disclose_missing_patches
          pr_reviewer.github_action_output = write_review_coverage
          main()
          PYTHON

          docker run --rm --entrypoint python \
            --mount "type=bind,src=$RUNNER_TEMP/pr-agent-deadline.py,dst=/tmp/pr-agent-deadline.py,readonly" \
            --mount "type=bind,src=$GITHUB_EVENT_PATH,dst=/tmp/pr-agent-event.json,readonly" \
            --mount "type=bind,src=$GITHUB_OUTPUT,dst=/app/pr-agent-output" \
            --env GITHUB_EVENT_NAME --env GITHUB_EVENT_PATH=/tmp/pr-agent-event.json \
            --env GITHUB_OUTPUT=/app/pr-agent-output \
            --env GITHUB_TOKEN --env OPENAI_API_KEY --env MINIMAX_API_KEY --env OPENAI_API_BASE \
            --env 'github_action_config.auto_review=true' --env 'github_action_config.auto_describe=true' \
            --env 'github_action_config.auto_improve=false' --env 'github_action_config.handle_push_trigger=true' \
            --env 'github_action_config.push_commands=["/review", "/describe"]' --env 'config.global_settings_repo=pr-agent-settings' \
            pragent/pr-agent@sha256:548e894a88071180832b2f4233f734d0acd0db1a879e2fcbaa70bac8b8372ebe \
            /tmp/pr-agent-deadline.py
        env:
          OPENAI_API_KEY: ${{ secrets.GLOBAL_LLM_API_KEY }}
          # litellm은 provider별로 다른 환경변수를 확인 — 둘 다 설정하여 어떤 모델이든 대응
          # (GLM은 OPENAI_API_KEY, MiniMax는 MINIMAX_API_KEY를 우선 확인)
          MINIMAX_API_KEY: ${{ secrets.GLOBAL_LLM_API_KEY }}
          # 중앙 비공개 pr-agent-settings 설정과 대상 PR에 모두 접근 가능한 Organization PAT
          GITHUB_TOKEN: ${{ secrets.GIT_PAT }}
          # PR-Agent 2026-10-05 패치(#3908) 이후 전역 설정 저장소 이름을 명시해야 .pr_agent.toml이 적용됨
          # 사용하는 LLM 인프라에 맞춰 아래 주소 중 하나를 활성화하십시오.
          # OPENAI_API_BASE: "https://api.z.ai/api/coding/paas/v4" # GLM 사용 시 (코딩 최적화 글로벌 엔드포인트)
          # OPENAI_API_BASE: "https://api.minimax.io/v1" # MiniMax 사용 시
          OPENAI_API_BASE: "https://token-plan-sgp.xiaomimimo.com/v1" # Xiaomi MiMo 사용 시 (OpenAI 호환 글로벌 엔드포인트)
```

---

## 4. Organization 전역 시크릿(Secret) 등록
공용 워크플로우가 개별 프로젝트에서 실행될 때 API 키를 안전하게 호출할 수 있도록 조직 레벨에 등록합니다.
1. **Organization Settings** -> **Security** -> **Secrets and variables** -> **Actions** 메뉴로 이동합니다.
2. **New organization secret** 버튼을 클릭합니다.
3. 아래 정보로 시크릿을 생성합니다.
   * **Name**: `GLOBAL_LLM_API_KEY`
   * **Value**: [보유 중인 Xiaomi MiMo API Key 입력 — 모델 전환 시 GLM/MiniMax 키로 교체 가능]
   * **Repository access**: **All repositories** 선택
4. 중앙 설정 저장소가 비공개인 경우, 대상 저장소와 `pr-agent-settings`를 모두 읽고 PR 댓글을 작성할 수 있는 PAT도 등록합니다.
   * **Name**: `GIT_PAT`
   * **권한**: 대상 저장소 및 `pr-agent-settings`의 Contents 읽기, Issues/Pull requests 쓰기
   * **Repository access**: AI 리뷰를 적용할 저장소와 `pr-agent-settings` 포함

> 기본 `secrets.GITHUB_TOKEN`은 워크플로가 실행되는 대상 저장소에만 한정되므로, 다른 비공개 저장소인 `pr-agent-settings`의 전역 설정을 읽는 현재 구조에는 사용할 수 없습니다. 중앙 설정 저장소가 공개이거나 GitHub App 설치 토큰으로 대체한 경우에만 PAT 제거를 검토하십시오.

---

## 5. Repository Rulesets을 통한 일괄 강제 배포
조직 내 모든 저장소에 별도의 작업 없이 워크플로우를 주입하는 핵심 단계입니다.
1. **Organization Settings** -> **Code, planning, and automation** -> **Repository rulesets** 메뉴로 이동합니다.
2. **New ruleset** -> **New repository ruleset**을 클릭합니다.
3. 규칙 세트를 다음과 같이 설정합니다:
   * **Ruleset Name**: `Global-AI-Review-Enforcement`
   * **Enforcement status**: **Evaluate** (우선 테스트) 또는 **Active** (즉시 적용)
     * **Evaluate**: 리뷰 워크플로는 실행·표시되지만 머지를 차단하지 않습니다(소프트 런칭용). 안정화 후 **Active**로 전환하면 강제 적용됩니다.
   * **Target repositories**: **All repositories** (원할 경우 특정 레포지토리 제외 가능)
   * **Target branches**: 기본 브랜치(`main`)를 포함하려면 반드시 전용 옵션인 **"Include default branch"**를 사용하십시오.
     * ⚠️ "Include by pattern" 입력란에 `~DEFAULT_BRANCH`를 직접 입력하면 **리터럴 문자열 패턴**으로 해석되어 매칭 대상이 0개("Applies to 0 targets")가 되고, 필수 워크플로가 어떤 PR에도 주입되지 않습니다. (2026-07-23 실제 장애 사례)
4. 아래 **Rules** 섹션에서 **"Require a workflow to pass before merging"** 조건을 찾아 체크합니다.
5. **Add workflow**를 눌러 아래 정보를 맵핑하고 저장합니다:
   * **Repository**: `pr-agent-settings`
   * **Workflow**: `.github/workflows/global-review.yml`

### ⚠️ 이미 열려 있던 PR이 "Waiting for workflow to run"에 멈췄을 때
GitHub 필수 워크플로는 **요구사항이 활성 상태로 적용된 이후에 발생한 PR 이벤트**(opened / synchronize / reopened)에 대해서만 실행을 생성합니다. 따라서 룰셋을 생성하거나 대상 브랜치를 수정하기 **전에 이미 열려 있던 PR**은 체크 항목이 "Expected — Waiting for workflow to run" 상태로 계속 대기하며 머지가 차단됩니다. (Actions 탭에도 큐/실행이 나타나지 않는 것이 특징입니다.)
* **해결책**: 해당 PR을 **닫았다 다시 열기(close + reopen)** 하거나 **새 커밋을 push**하여 새 PR 이벤트를 발생시키면 워크플로가 실행됩니다. close+reopen 시 `/review`·`/describe`도 함께 생성됩니다. (2026-07-23 DynamicNavigation PR #39에서 close+reopen으로 해소 확인)
* 룰셋 적용 여부는 **Rulesets Insights** 또는 대상 PR의 **Checks** 탭에서 필수 체크가 실제로 생성되었는지 확인하십시오.

### ⚠️ PR이 "Expected — Waiting for status to be reported"에 영구 멈출 때 (concurrency 함정)
워크플로의 `concurrency`에 `cancel-in-progress: true`를 사용하면 필수 체크가 **영구 대기**하며 머지가 막힐 수 있습니다. 필수 체크는 해당 PR head의 **최신 run 상태**를 기준으로 판정하는데, GitHub는 concurrency 취소 순서를 보장하지 않아 **최신 run이 'cancelled'로 종료될 수 있고, cancelled run은 status를 보고하지 않으므로** 체크가 "Expected — Waiting for status to be reported" 상태에서 더 이상 진행되지 않기 때문입니다. (GitHub Support 공식 확인: [community #77942](https://github.com/orgs/community/discussions/77942), [community #26698](https://github.com/orgs/community/discussions/26698))
* **특히 위험한 시나리오**: conflict가 장기간 방치된 PR에서 충돌 해결 커밋을 push하면 쌓여 있던 이벤트가 한꺼번에 처리되며 취소 경쟁이 발생하고, 이 상태에서는 **close + reopen조차 같은 concurrency 그룹의 잔여 run에 가로막혀 재현되지 않습니다.** (2026-09-08 실제 장애 사례 — Ruleset 체크 강제화를 해제하고 머지했던 사고)
* **근본 해결**: 본 저장소의 `global-review.yml`은 `cancel-in-progress: false`로 설정되어 있어야 합니다. `true`로 되돌리지 마십시오. 큐 순차 실행의 비용(이전 run 대기)은 있지만, 최신 run이 항상 status를 보고하므로 머지 블로킹은 발생하지 않습니다.
* **이미 멈춘 PR의 복구 방법** (확실성 순):
  1. **빈 커밋 push** — `git commit --allow-empty -m "retrigger review" && git push` 로 새 `synchronize` 이벤트를 강제 발생 (가장 확실)
  2. **Re-run** — 대상 저장소 Actions 탭에서 취소됐거나 실패한 해당 run 선택 → **Re-run all jobs**
  3. **close + reopen** — `cancel-in-progress: false` 상태에서는 유효한 복구 수단 (과거 사례에서 해소 확인)
  4. 위의 모든 방법이 실패하면 룰셋의 필수 워크플로 조건을 임시 해제 후 재등록하여 체크 상태를 초기화
  5. 긴급 시 **Bypass list** 우회 머지 (아래 섹션 참조)

### 🚨 긴급 머지가 필요할 때 — Bypass list 설정 (권장)
리뷰 완료 여부와 관계없이 긴급하게 머지해야 하는 경우가 있으므로, Rulesets의 **Bypass list**에 우회 권한을 지정해 둡니다.
1. 해당 룰셋 편집 화면에서 **Bypass list** 섹션 → **Add bypass**를 클릭합니다.
2. 우회 권한을 부여할 대상을 추가합니다:
   * 역할: **Repository admin**, **Organization owner** 등
   * 또는 특정 팀(예: oncall·릴리즈 담당 팀)이나 GitHub App
3. **Bypass mode**를 선택합니다:
   * **Always**: 모든 보호 규칙 우회
   * **For pull requests only**: PR 관련 규칙(필수 워크플로 등)만 우회하고 다른 보호는 유지 — 권장
4. 저장하면, 지정된 인원은 필수 체크가 대기 중이거나 실패해도 머지 박스에서 **"Bypass required checks and merge"**로 긴급 머지할 수 있습니다. 모든 우회 이력은 **Rulesets Insights**에 감사 로그로 남습니다.

> ⚠️ 구 브랜치 보호(Branch protection)의 "Include administrators" 같은 **관리자 암묵 우회는 Rulesets에 없습니다.** Organization Owner라도 Bypass list에 추가되지 않으면 머지가 차단되므로 반드시 위 설정이 필요합니다.
>
> 참고: 필수 워크플로 규칙 자체를 제거하면 워크플로 주입 메커니즘이 함께 사라집니다(규칙이 곧 주입입니다). 따라서 규칙 삭제는 우회 옵션이 아니며, 임시로 전 조직의 차단을 풀려면 Enforcement status를 **Evaluate**로 전환하십시오.

---

## 6. 팀원들을 위한 사용 방법 및 가이드

시스템 구축이 완료되면 팀원들은 별도의 설정 없이 평소대로 PR을 생성하면 됩니다.

### 자동 기능
* **PR 생성 시**: AI가 코드 변경점을 요약하여 상세 안내를 작성하고(`/describe`), 곧바로 한 줄 단위 코드 리뷰 댓글 및 취약점 분석 결과(`/review`)를 PR 창에 남깁니다.
* **PR에 새 커밋 push 시**: 진행 중인 실행이 있으면 새 실행이 대기열에 들어가 순차 처리되고, 최신 커밋 기준으로 `/review`와 `/describe`가 다시 실행됩니다.
* **실행 제한**: 동일 PR의 실행은 PR 단위 concurrency 그룹으로 직렬화되며, 외부 LLM 또는 네트워크 응답이 지연되어도 10분 후 자동 종료됩니다.

### 댓글 명령은 지원하지 않음
현재 조직 전역 배포는 Repository Rulesets의 **Require a workflow to pass before merging** 기능으로 `pull_request` 이벤트를 주입하는 방식입니다. 이 방식은 대상 저장소의 PR 댓글에서 발생하는 `issue_comment` 또는 코드 리뷰 스레드의 `pull_request_review_comment` 이벤트를 중앙 워크플로로 전달하지 않습니다.

따라서 PR 댓글에 `/review`, `/improve`, `/ask`를 입력해도 새 AI 리뷰 실행이 생성되지 않으며, 이 댓글 자체가 전역 워크플로의 queued/hang 원인이 되지도 않습니다. 재리뷰가 필요하면 새 커밋을 push하거나 PR을 닫았다 다시 여십시오.

댓글 명령이 필요한 저장소는 다음 중 하나를 별도로 구성해야 합니다.
* 해당 저장소의 기본 브랜치에 `issue_comment` 및 필요 시 `pull_request_review_comment`를 처리하는 전용 PR-Agent 워크플로 추가
* 대상 저장소와 중앙 설정 저장소에 Qodo Merge GitHub App 설치

> `/ask`를 PR의 일반 대화 댓글에서 사용할 때는 `issue_comment`, 코드 줄의 리뷰 스레드에서 사용할 때는 `pull_request_review_comment` 이벤트가 필요합니다. 이 구성은 현재 Ruleset 전역 워크플로의 지원 범위 밖입니다.

---

## 7. 고급 활용 및 예외 처리 (고급팀 가이드)

### 특정 프로젝트에서 별도의 프롬프트/규칙을 쓰고 싶을 때
기본적으로 공용 저장소의 `.pr_agent.toml` 정책을 따르지만, 특정 프로젝트 저장소 루트에 `.pr_agent.toml`을 직접 생성하여 작성하면 **그 개별 저장소의 설정이 최우선(Override)으로 적용**됩니다. (예: 특정 팀만 영어로 리뷰를 받거나 점수 산정 방식을 다르게 하고 싶을 때 활용)

### ⚠️ 중요 주의 사항 (트러블슈팅)
GitHub 정책에 따라, 조직 단위로 전역 워크플로우를 배포하더라도 **대상이 되는 프로젝트 저장소 내에 어떠한 GitHub Actions 파일(`.github/workflows/*.yml`)도 존재하지 않는 완전 빈 상태**라면 전역 워크플로우가 실행되지 않는 이슈가 있습니다.
* **해결책**: AI 리뷰가 작동하지 않는 저장소가 있다면, 해당 저장소 내에 워크플로 표지 파일(`pr_review.yml`)을 하나 생성해 두면 정상 작동합니다. 이미 빌드/배포 CI를 쓰는 저장소는 별도 조치가 필요 없습니다.

#### 🚫 표지 파일은 반드시 "유효한 워크플로 YAML"이어야 합니다
빈 파일(0바이트)이나 유효하지 않은 YAML을 넣으면 **절대 안 됩니다.** GitHub가 해당 파일을 "Invalid workflow file"으로 처리하고, 그 파일이 포함된 브랜치에 push할 때마다 **이름이 `.github/workflows/pr_review.yml`인 실패 워크플로 실행**을 생성합니다. 이 실패 실행은 Actions 탭을 어지럽히고 **Actions 사용 시간(minutes)을 소모**하며, 소진 시 필수 워크플로 실행 자체가 막힐 수 있습니다("You may have run out of available minutes with this required workflow" 메시지).
* **올바른 표지 파일 예시**: 자동 실행되지 않는 수동 트리거 전용 워크플로로 생성합니다.

```yaml
# 자리표시(placeholder) 워크플로 — Organization 전역 주입 워크플로
# (pr-agent-settings의 global-review.yml)의 트리거 조건을 만족시키기 위한 표지 파일입니다.
# 실제 AI 리뷰는 조직 주입 워크플로가 수행하며, 이 파일은 자동 실행되지 않고
# 어떠한 작업도 수행하지 않습니다.
name: PR Review (placeholder)
on:
  workflow_dispatch:  # 수동 트리거 전용 — push/PR 시 자동 실행되지 않음
jobs:
  noop:
    runs-on: ubuntu-latest
    steps:
      - run: 'true'
```

---

**문서 관련 문의 및 개선 제안**: [본인 슬랙 아이디/이메일]
