"""Gemini를 실제로 부르지 않고 '비슷한 코멘트 걸러내기' 로직만 확인하는 테스트.

실행: backend 폴더에서 `python test_diversity.py`
"""
import os
import sys
import types as _types

# --- google.genai / dotenv가 없어도 돌아가도록 가짜 모듈을 끼워 넣는다 ---------
os.environ.setdefault("GEMINI_API_KEY", "test-key")
if "dotenv" not in sys.modules:
    try:
        import dotenv  # noqa: F401
    except ImportError:
        fake_dotenv = _types.ModuleType("dotenv")
        fake_dotenv.load_dotenv = lambda *a, **k: None
        sys.modules["dotenv"] = fake_dotenv

fake_google = _types.ModuleType("google")
fake_genai = _types.ModuleType("google.genai")
fake_genai_types = _types.ModuleType("google.genai.types")
fake_genai.Client = lambda api_key=None: None
fake_genai_types.GenerateContentConfig = lambda **kw: kw
fake_genai.types = fake_genai_types
fake_google.genai = fake_genai
sys.modules.update({
    "google": fake_google,
    "google.genai": fake_genai,
    "google.genai.types": fake_genai_types,
})

import ai_comment  # noqa: E402
from examples import EXAMPLES  # noqa: E402
from schemas import ReportInput, TestResult  # noqa: E402


def make_input(**over):
    base = dict(
        student_name="민준", grade="5학년", week="12월 2주차", attendance="출석",
        books="디딤돌 응용", units=["4단원 도형의 이동"], homework_submit="100%",
        homework_quality="상", attitude="집중을 잘함",
        test_results=[TestResult(unit="4단원", total=20, correct=20)],
        weak_points="서술형 풀이 과정", plan="서술형 문제 매주 2개",
        reference_note="이번 월말평가는 응용단계로 실시",
    )
    base.update(over)
    return ReportInput(**base)


ORIGINAL = (
    "이번 월말평가는 응용단계로 실시하였고 민준이는 4단원 도형의 이동에서 만점을 받았습니다\n"
    "수업 시간에 집중을 잘하고 과제도 빠짐없이 성실하게 해 오고 있습니다\n"
    "다만 서술형 문제에서 풀이 과정을 생략하는 경우가 있어 보완이 필요합니다\n"
    "앞으로 매주 서술형 문제를 두 개씩 풀며 과정을 쓰는 연습을 하겠습니다\n"
    "민준이가 지금처럼 차근차근 실력을 쌓아갈 수 있도록 지도하겠습니다."
)


def test_copy_ratio():
    copied = copy_of_example = EXAMPLES[0]
    assert ai_comment.copy_ratio(copy_of_example) > ai_comment.MAX_COPY_RATIO
    assert ai_comment.copy_ratio(ORIGINAL) <= ai_comment.MAX_COPY_RATIO
    print("copy_ratio  예시 그대로:", round(ai_comment.copy_ratio(copied), 2),
          "/ 새로 쓴 코멘트:", round(ai_comment.copy_ratio(ORIGINAL), 2))


def test_prompt_uses_few_examples_and_rate():
    prompt = ai_comment.build_prompt(make_input(), ai_comment._pick_examples())
    assert prompt.count("작성 예시 ") == ai_comment.NUM_EXAMPLES
    assert "정답률 100%, 만점" in prompt
    print("prompt  예시 개수:", prompt.count("작성 예시 "), "/ 정답률 표시 OK")


def test_retry_when_copied():
    ai_comment._recent_comments.clear()
    outputs = iter([EXAMPLES[0], ORIGINAL])
    calls = []

    def fake_call(prompt):
        calls.append(prompt)
        return next(outputs)

    ai_comment._call_gemini = fake_call
    result = ai_comment.generate_ai_comment(make_input())
    assert result == ORIGINAL and len(calls) == 2
    print("retry  첫 결과(베낌) 버리고 두 번째 결과 선택, 호출 횟수:", len(calls))


def test_recent_similarity_blocks_same_comment():
    ai_comment._recent_comments.clear()
    ai_comment._recent_comments.append(ORIGINAL)
    calls = []

    def fake_call(prompt):
        calls.append(prompt)
        return ORIGINAL  # 계속 똑같은 코멘트만 나오는 경우

    ai_comment._call_gemini = fake_call
    ai_comment.generate_ai_comment(make_input())
    assert len(calls) == ai_comment.MAX_TRIES
    print("recent  직전과 같은 코멘트면 최대", len(calls), "번까지 다시 생성")


def test_revision_skips_check():
    calls = []
    ai_comment._call_gemini = lambda p: calls.append(p) or "수정된 코멘트"
    out = ai_comment.generate_ai_comment(
        make_input(previous_comment=ORIGINAL, revision_request="더 짧게")
    )
    assert out == "수정된 코멘트" and len(calls) == 1
    print("revision  수정 요청은 한 번만 호출")


if __name__ == "__main__":
    test_copy_ratio()
    test_prompt_uses_few_examples_and_rate()
    test_retry_when_copied()
    test_recent_similarity_blocks_same_comment()
    test_revision_skips_check()
    print("\n모든 테스트 통과")
