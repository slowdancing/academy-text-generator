import os
import random
import re
import time
from collections import deque
from difflib import SequenceMatcher

from dotenv import load_dotenv
from google import genai
from google.genai import types

from examples import EXAMPLES
from schemas import ReportInput

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

if not GEMINI_API_KEY:
    raise ValueError("GEMINI_API_KEY가 환경변수에 설정되어 있지 않습니다.")

client = genai.Client(api_key=GEMINI_API_KEY)


# ---------------------------------------------------------------------------
# 코멘트가 서로 너무 비슷하게 나오는 문제를 줄이기 위한 설정
# ---------------------------------------------------------------------------
# 1) 예시를 매번 전부 넣지 않고 몇 개만 무작위로 골라 넣는다.
#    (예시 14개를 다 넣으면 모델이 예시에 반복되는 문장을 그대로 베꼈다.)
NUM_EXAMPLES = 3

# 2) 샘플링 온도를 조금 올려 표현이 다양해지게 한다.
TEMPERATURE = 1.0
TOP_P = 0.95

# 3) 생성된 코멘트를 코드로 검사해서, 너무 비슷하면 다시 생성한다.
MAX_TRIES = 3                  # 최대 생성 횟수 (가장 덜 비슷한 결과를 고름)
COPY_SENTENCE_THRESHOLD = 0.85  # 예시 문장과 이 이상 비슷하면 "베낀 문장"으로 본다
MAX_COPY_RATIO = 0.4           # 베낀 문장 비율이 이걸 넘으면 다시 생성
MAX_RECENT_SIMILARITY = 0.6    # 최근에 만든 코멘트와 이 이상 비슷하면 다시 생성

# 최근에 만든 코멘트 (서버가 재시작되면 비워진다)
_recent_comments: deque = deque(maxlen=20)


# ---------------------------------------------------------------------------
# 유사도 계산 (LLM을 쓰지 않고 문자열 비교로만 판단)
# ---------------------------------------------------------------------------
def _normalize(text: str) -> str:
    """공백·문장부호·앞의 '-'를 지워서 비교하기 쉽게 만든다."""
    return re.sub(r"[\s\.\,\-!?~]", "", text)


def _split_sentences(text: str) -> list[str]:
    """줄바꿈과 마침표 기준으로 문장을 나누고, 너무 짧은 조각은 버린다."""
    pieces = re.split(r"[\n]+|(?<=[.!?])\s+", text)
    return [p.strip() for p in pieces if len(_normalize(p)) >= 8]


def _similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, _normalize(a), _normalize(b)).ratio()


_EXAMPLE_SENTENCES = [s for ex in EXAMPLES for s in _split_sentences(ex)]


def copy_ratio(comment: str) -> float:
    """코멘트 문장 중 예시 문장을 거의 그대로 가져온 문장의 비율.

    첫 문장(평가 소개)과 마지막 문장(마무리 인사)은 원래 정해진 틀이라 검사에서 뺀다.
    """
    sentences = _split_sentences(comment)
    body = sentences[1:-1] if len(sentences) > 2 else sentences
    if not body:
        return 0.0
    copied = 0
    for sentence in body:
        best = max((_similarity(sentence, ex) for ex in _EXAMPLE_SENTENCES), default=0.0)
        if best >= COPY_SENTENCE_THRESHOLD:
            copied += 1
    return copied / len(body)


def recent_similarity(comment: str) -> float:
    """최근에 만든 다른 코멘트들과의 최대 유사도."""
    return max((_similarity(comment, prev) for prev in _recent_comments), default=0.0)


def diversity_score(comment: str) -> float:
    """1 이하면 통과. 클수록 예시나 최근 코멘트와 비슷하다는 뜻."""
    return max(
        copy_ratio(comment) / MAX_COPY_RATIO,
        recent_similarity(comment) / MAX_RECENT_SIMILARITY,
    )


# ---------------------------------------------------------------------------
# 프롬프트
# ---------------------------------------------------------------------------
def _test_line(unit: str, total: int, correct: int) -> str:
    if total <= 0:
        return f"- {unit}: {correct}개 정답"
    rate = round(correct / total * 100)
    note = ", 만점" if correct == total else ""
    return f"- {unit}: {total}문항 중 {correct}개 정답 (정답률 {rate}%{note})"


def build_prompt(data: ReportInput, examples: list[str]) -> str:
    test_summary = "\n".join(
        _test_line(r.unit, r.total, r.correct) for r in data.test_results
    )
    units_summary = "\n".join(f"- {unit}" for unit in data.units if unit.strip())
    examples_text = "\n\n".join(
        f"작성 예시 {i}:\n{ex}" for i, ex in enumerate(examples, start=1)
    )

    base_prompt = f"""
너는 초등 수학 학원 선생님이다.
학부모에게 보낼 주간 학습 안내 문자에 들어갈 코멘트를 작성해라.

아래 작성 예시는 말투와 분위기만 참고해라.
예시의 문장을 그대로 가져다 쓰지 말고, 이 학생의 정보에 맞는 문장으로 새로 써라.

{examples_text}

작성 규칙:
- 출력은 코멘트 본문만 작성할 것
- "AI가 참고해야 할 초반 내용"은 첫 문장을 만드는 데 가장 우선적으로 사용할 것
- 첫 문장은 사용자가 입력한 초반 내용을 바탕으로 "이번 월말평가는 ~하였습니다", "이번 수업에서는 ~하였습니다"처럼 자연스럽게 작성할 것
- 사용자가 입력한 초반 내용을 그대로 복사하지 말고 학부모 문자 말투로 자연스럽게 다듬을 것
- 학생 정보에 있는 구체적인 내용(단원 이름, 정답률이나 만점, 수업 태도, 과제, 보완점) 중 최소 2가지를 문장에 직접 넣을 것
- 학생 정보에 없는 내용(선행 진도, 교재 이름, 글씨 지도 등)을 예시에서 가져와 지어내지 말 것
- 예시에 반복해서 나오는 문장(예: "정확한 개념정리와 그 개념이 ~ 지도하겠습니다")을 그대로 쓰지 말 것
- 4~6문장으로 작성할 것
- 너무 AI처럼 과장된 표현을 쓰지 말 것
- "매우 훌륭합니다", "탁월합니다", "놀라운 성과입니다" 같은 과한 표현 금지
- 학원에서 학부모에게 문자 보내는 느낌으로 작성할 것
- 문장 순서는 초반 평가 내용 → 이번 학습에서 잘한 점 → 보완 단원 → 향후 지도 계획 → 마무리 순서로 작성할 것
- 보완점은 부드럽게 말하되 숨기지 말 것
- 마지막 문장은 "~지도하겠습니다." 형태로 끝내되, 이 학생에게 맞는 내용으로 쓸 것
- 제목, 번호, 따옴표, 마크다운 기호는 출력하지 말 것

학생 정보:
- 이름: {data.student_name}
- 학년: {data.grade}
- 주차: {data.week}
- 출결: {data.attendance}
- 학습 교재: {data.books}
- 학습 단원:
{units_summary}
- 수업 태도: {data.attitude}
- 과제 제출률: {data.homework_submit}
- 과제 완성도: {data.homework_quality}
- 평가 결과:
{test_summary}
- AI가 참고해야 할 초반 내용: {data.reference_note}
- 보완이 필요한 부분: {data.weak_points}
- 향후 지도 계획: {data.plan}
"""

    revision_request = data.revision_request.strip()
    previous_comment = data.previous_comment.strip()

    if revision_request and previous_comment:
        base_prompt += f"""

지금은 코멘트를 처음부터 새로 쓰는 것이 아니라, 아래 "이전 코멘트"를 선생님의
수정 지시에 맞게 고쳐 쓰는 상황이다.

이전 코멘트:
{previous_comment}

선생님의 수정 지시:
{revision_request}

수정 규칙:
- 이전 코멘트를 기반으로, 수정 지시에서 요청한 부분만 반영해 자연스럽게 고칠 것
- 수정 지시와 무관한 나머지 내용과 말투, 문장 순서는 최대한 유지할 것
- 위에 있는 작성 규칙(말투, 문장 수, 과장 표현 금지, 마무리 문장 등)은 그대로 지킬 것
- 수정된 코멘트 본문만 출력하고, 설명이나 변경 내역은 쓰지 말 것
"""

    return base_prompt


# ---------------------------------------------------------------------------
# Gemini 호출
# ---------------------------------------------------------------------------
def _call_gemini(prompt: str) -> str:
    models = [
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
    ]
    config = types.GenerateContentConfig(temperature=TEMPERATURE, top_p=TOP_P)

    last_error = None

    for model in models:
        for attempt in range(3):
            try:
                response = client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=config,
                )

                if not response.text:
                    raise ValueError("Gemini 응답이 비어 있습니다.")

                return response.text.strip()

            except Exception as e:
                last_error = e
                print(
                    f"GEMINI ERROR | model={model} | attempt={attempt + 1} | error={repr(e)}"
                )

                time.sleep(1.5)

    raise RuntimeError(f"Gemini 코멘트 생성 실패: {repr(last_error)}")


def _pick_examples() -> list[str]:
    return random.sample(EXAMPLES, k=min(NUM_EXAMPLES, len(EXAMPLES)))


def generate_ai_comment(data: ReportInput) -> str:
    # 수정 요청은 이전 코멘트를 유지하는 게 목적이라 유사도 검사를 하지 않는다.
    if data.revision_request.strip() and data.previous_comment.strip():
        return _call_gemini(build_prompt(data, _pick_examples()))

    best_score, best_comment = None, None

    for attempt in range(MAX_TRIES):
        comment = _call_gemini(build_prompt(data, _pick_examples()))
        score = diversity_score(comment)
        print(
            f"DIVERSITY | try={attempt + 1} | copy_ratio={copy_ratio(comment):.2f}"
            f" | recent_sim={recent_similarity(comment):.2f} | score={score:.2f}"
        )

        if best_score is None or score < best_score:
            best_score, best_comment = score, comment

        if score <= 1.0:
            break

    _recent_comments.append(best_comment)
    return best_comment
