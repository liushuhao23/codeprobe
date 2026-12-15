from json import dumps, loads
from pathlib import Path
from subprocess import check_call, check_output
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

root = Path(__file__).resolve().parent
baseUrl = "http://127.0.0.1:4173"


def requestApi(path, method="GET", body=None):
    request = Request(
        f"{baseUrl}/api/m0/{path}",
        data=None if body is None else dumps(body).encode(),
        method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=2) as response:
            return response.status, loads(response.read())
    except HTTPError as error:
        return error.code, loads(error.read())


def waitForHealth():
    deadline = monotonic() + 60
    while monotonic() < deadline:
        try:
            if requestApi("health") == (200, {"ready": True}):
                return
        except (URLError, OSError, ValueError):
            pass
        sleep(1)
    raise RuntimeError("前端代理未在 60 秒内连通后端。")


def checkDatabaseIsolation():
    result = check_output(
        [
            "docker", "compose", "exec", "-T", "postgres",
            "psql", "-U", "postgres", "-d", "codeprobe", "-At", "-v", "ON_ERROR_STOP=1",
            "-c",
            """
            SELECT to_regclass('business.alembic_version') IS NOT NULL,
                   to_regclass('checkpoint.checkpoints') IS NOT NULL,
                   NOT has_schema_privilege('business', 'checkpoint', 'USAGE'),
                   NOT has_schema_privilege('checkpoint', 'business', 'USAGE');
            """,
        ],
        cwd=root, text=True,
    )
    assert result.strip() == "t|t|t|t", result


def verifyRestart():
    waitForHealth()
    with urlopen(f"{baseUrl}/m0", timeout=2) as response:
        assert "<title>CodeProbe</title>" in response.read().decode()
    checkDatabaseIsolation()
    status, original = requestApi("sessions", "POST")
    assert status == 201 and original["status"] == "awaitingAnswer", original
    sessionPath = f'sessions/{original["sessionId"]}'
    answerPath = f"{sessionPath}/answer"
    answer = {"questionId": original["question"]["questionId"], "answerText": "我负责前端页面。"}

    check_call(["docker", "compose", "restart", "backend"], cwd=root)
    waitForHealth()
    assert requestApi(sessionPath) == (200, original), "重启后会话或题目不一致"
    assert requestApi(answerPath, "POST", {**answer, "answerText": "  "})[0] == 422
    assert requestApi(answerPath, "POST", {**answer, "questionId": "00000000-0000-0000-0000-000000000000"})[0] == 409
    expected = {**original, "status": "completed"}
    assert requestApi(answerPath, "POST", answer) == (200, expected)
    assert requestApi(sessionPath) == (200, expected)
    assert requestApi(answerPath, "POST", answer)[0] == 409
    print("通过：迁移与角色隔离、前端代理、重启后恢复同一道题、合法续答与无效提交校验。")


if __name__ == "__main__":
    verifyRestart()
