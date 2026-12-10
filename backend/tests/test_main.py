from app import main


def test_spa_file_stays_inside_the_build(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html></html>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    secret = tmp_path / "secret.txt"
    secret.write_text("SECRET")
    monkeypatch.setattr(main, "_dist", dist)

    assert main._spa_file("assets/app.js") == (dist / "assets" / "app.js").resolve()
    assert main._spa_file("index.html") == (dist / "index.html").resolve()

    assert main._spa_file("") is None
    assert main._spa_file("missing.js") is None
    # path traversal must never escape the frontend build
    assert main._spa_file("../secret.txt") is None
    assert main._spa_file("assets/../../secret.txt") is None
    assert main._spa_file(str(secret)) is None
