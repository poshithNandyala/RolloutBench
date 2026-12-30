import json
import threading
from io import BytesIO
from pathlib import Path
from wsgiref.simple_server import make_server

import pytest

from rolloutbench import SuiteError, evaluate
from rolloutbench.cli import main
from rolloutbench.workspace import Workspace, _summary, application

CONFIG = """project="Support desk"
approvals=2
[members.bot]
role="publisher"
key_env="BOT"
[members.alex]
role="reviewer"
key_env="ALEX"
[members.bo]
role="reviewer"
key_env="BO"
[members.sam]
role="viewer"
key_env="SAM"
"""
ROOT = Path(__file__).parents[1] / "rolloutbench" / "assets" / "starter"
KEYS = {user: "Bearer " + user * 32 for user in ("BOT", "ALEX", "BO", "SAM")}


@pytest.fixture()
def team(tmp_path, monkeypatch):
    for k, v in KEYS.items():
        monkeypatch.setenv(k, v[7:])
    config = tmp_path / "private.toml"
    config.write_text(CONFIG)
    monkeypatch.setenv("ROLLOUTBENCH_WORKSPACE", str(config))
    return application()


@pytest.fixture()
def report(tmp_path):
    return evaluate(ROOT / "fixed.toml").write(tmp_path, include_values=True, html=False)


def publish(team, report):
    summary = _summary(report)
    return team.perform(KEYS["BOT"], dict(op="publish", summary=summary))


def test_review_hold_new_vote_and_audit(team, report):
    row = publish(team, report)
    assert not row["ready"] and row == publish(team, report)
    target = dict(id=row["id"], digest=row["digest"])

    def vote(user, decision="approve"):
        return team.perform(KEYS[user], dict(op="review", decision=decision, **target))

    for user in ("SAM", "BOT"):
        with pytest.raises(PermissionError):
            vote(user)
    assert not vote("ALEX")["ready"]
    assert not vote("ALEX")["ready"]
    assert vote("BO")["ready"]
    assert not vote("ALEX", "hold")["ready"]
    assert not team.perform(KEYS["BOT"], dict(op="gate", **target))["ready"]
    assert vote("ALEX")["ready"]
    result = application().perform(KEYS["SAM"], dict(op="audit", id=row["id"]))
    assert (
        result["ready"] and len(result["events"]) == 5 and result["events"][1]["decision"] == "hold"
    )
    assert result["reviews"] == {"alex": "approve", "bo": "approve"}


def test_revoked_reviewer_and_database_reuse(team, report, tmp_path):
    row = publish(team, report)
    for user in ("BO", "ALEX"):
        team.perform(
            KEYS[user], dict(op="review", id=row["id"], digest=row["digest"], decision="approve")
        )
    config = tmp_path / "private.toml"
    config.write_text(CONFIG.replace("[members.bo]", "[members.new_reviewer]"))
    assert not Workspace(config).perform(KEYS["SAM"], {"op": "list"})["runs"][0]["ready"]
    config.write_text(CONFIG.replace("Support desk", "Unrelated"))
    with pytest.raises(SuiteError):
        Workspace(config)


def test_blocked_and_filtered(team, tmp_path):
    path = evaluate(ROOT / "bench.toml").write(tmp_path, html=False)
    row = publish(team, path)
    for user in ("ALEX", "BO"):
        assert not team.perform(
            KEYS[user], dict(op="review", id=row["id"], digest=row["digest"], decision="approve")
        )["ready"]
    case = json.loads(path.read_text())["rows"][0]["id"]
    filtered = evaluate(ROOT / "bench.toml", only=case).write(tmp_path, html=False)
    with pytest.raises(SuiteError):
        publish(team, filtered)


def test_metadata_only_and_access(team, report):
    item = _summary(report)
    publish(team, report)
    assert "rows" not in item and "input" not in item and "output" not in item
    for change in [
        dict(prompt="sensitive"),
        dict(total=-1),
        dict(project="Other"),
        dict(digest="0" * 64),
        dict(ok=1),
    ]:
        with pytest.raises(ValueError):
            team.perform(KEYS["BOT"], {"op": "publish", "summary": item | change})
    with pytest.raises(PermissionError):
        team.perform(KEYS["SAM"], {"op": "publish", "summary": item})
    with pytest.raises(PermissionError):
        team.perform("Bearer wrong", {"op": "list"})
    with pytest.raises(ValueError):
        team.perform(KEYS["BOT"], {"op": "gate", "id": item["id"], "digest": "0" * 64})


@pytest.mark.parametrize("change", ["short", "duplicate", "missing", "quorum", "role"])
def test_invalid_config(team, monkeypatch, tmp_path, change):
    if change == "short":
        monkeypatch.setenv("BOT", "oops")
    if change == "duplicate":
        monkeypatch.setenv("BOT", KEYS["BO"][7:])
    if change == "missing":
        monkeypatch.delenv("BOT")
    if change == "quorum":
        (tmp_path / "private.toml").write_text(CONFIG.replace("approvals=2", "approvals=3"))
    if change == "role":
        (tmp_path / "private.toml").write_text(CONFIG.replace("publisher", "admin"))
    with pytest.raises(SuiteError):
        application()


def test_server_boundary(team):
    def send(path="/v1", method="POST", body=b"{}", token=""):
        headers = []
        data = team(
            {
                "REQUEST_METHOD": method,
                "PATH_INFO": path,
                "wsgi.input": BytesIO(body),
                "CONTENT_TYPE": "application/json",
                "CONTENT_LENGTH": str(len(body)),
                "HTTP_AUTHORIZATION": token,
            },
            lambda status, head: headers.append((status, dict(head))),
        )
        return int(headers[0][0].split()[0]), headers[0][1], data[0]

    status, headers, html = send("/", "GET")
    assert status == 200 and b"Workspace token" in html and headers["Cache-Control"] == "no-store"
    assert send()[0] == 403 and send("/other")[0] == 404
    assert send(body=b"x" * 32769)[0] == 400 and send(body=b"[]")[0] == 400
    assert send(body=b'{"op":"list","op":"list"}', token=KEYS["SAM"])[0] == 400
    assert send(body=b'{"op":"list"}', token=KEYS["SAM"])[0] == 200


def test_real_client_and_server(team, report, capsys):
    with make_server("127.0.0.1", 0, team) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        args = ["--url", f"http://127.0.0.1:{server.server_port}", "--token-env", "BOT"]

        def call(action, ref=report):
            return main(["workspace", action, str(ref), *args])

        try:
            assert call("publish") == 0 and call("gate") == 1
            s = _summary(report)
            for user in ("BO", "ALEX"):
                team.perform(
                    KEYS[user],
                    dict(op="review", id=s["id"], digest=s["digest"], decision="approve"),
                )
            assert call("gate") == 0 and call("audit", s["id"]) == 0
            value = json.loads(report.read_text())
            value["rows"][0]["input"] = "different"
            report.write_text(json.dumps(value))
            assert call("gate") == 2 and call("publish") == 2
            assert KEYS["BOT"][7:] not in str(capsys.readouterr())
        finally:
            server.shutdown()
            worker.join()
