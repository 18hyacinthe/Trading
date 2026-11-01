import pytest

from robot import execution, sante


@pytest.fixture(autouse=True)
def pas_de_reseau(monkeypatch, tmp_path):
    """Aucun test n'envoie de vraie notification, même avec NTFY_TOPIC ou HEALTHCHECK_URL dans le .env,
    ni n'écrit dans le vrai état de santé du robot."""
    def refuser(*a, **k):
        raise RuntimeError("réseau interdit pendant les tests")
    monkeypatch.setattr(sante.urllib.request, "urlopen", refuser)
    monkeypatch.setattr(sante, "ETAT", tmp_path / "sante.json")
    monkeypatch.setattr(execution, "SECTION_CRITIQUE", tmp_path / "ordre_en_cours.txt")
