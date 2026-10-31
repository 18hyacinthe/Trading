from robot import config


def test_ecrire_changes_one_line_and_keeps_its_comment(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("ANTHROPIC_API_KEY=secret\nARRET_URGENCE=false   # true = le robot ne fait plus rien\nDRY_RUN=true\n",
                   encoding="utf-8")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    config.ecrire("ARRET_URGENCE", "true")
    config.ecrire("NOUVEAU", "1")
    assert env.read_text(encoding="utf-8").splitlines() == [
        "ANTHROPIC_API_KEY=secret",
        "ARRET_URGENCE=true  # true = le robot ne fait plus rien",
        "DRY_RUN=true",
        "NOUVEAU=1",
    ]
