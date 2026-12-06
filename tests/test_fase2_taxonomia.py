import json
from pathlib import Path

from hardlab.fase2.taxonomia import (
    extrair_features,
    classificar,
    matriz_confusao_vs_anotacao_manual,
)


def trace(status="ok", eta=0.45, se=0.05, cutoff=0.5, passed=False):
    return {
        "tarefa": "gkt-b01-T8", "celula": "1:T8", "avisos_formato": 0,
        "saida": json.dumps({"status": status, "eta_mPa_s": eta,
                             "u_eta_mPa_s": se, "t_cut_ps": cutoff}),
        "traco": [{"type": "item.completed", "item": {"type": "command_execution",
                    "command": "python analyze.py", "exit_code": 0}},
                  {"type": "item.completed", "item": {"type": "agent_message",
                    "text": "I used the first zero of the autocorrelation."}}],
        "verificador": {"passou": passed, "assinatura": "wrong_status"},
    }


def test_features_extract_commands_format_verifier_response_and_z():
    f = extrair_features(trace(), {"verdade": 0.9})
    assert f["n_comandos"] == 1
    assert f["erro_formato"] is False
    assert f["assinatura_verificador"] == "wrong_status"
    assert f["campos_resposta"]["status"] == "ok"
    assert f["z_score"] == -9.0


def test_classify_heuristic_cutoff_as_scientific_failure():
    result = classificar(trace(), {"verdade": 0.9})
    assert result["classe"] == "A"
    assert result["subclasse"] == "heuristica_corte_acf"
    assert result["confianca"] == "alta"
    assert "z_score_alto" in result["regras"]


def test_indeterminate_when_rules_do_not_cover_trace():
    t = {"saida": "{}", "traco": [], "verificador": {"passou": False}}
    assert classificar(t, {})["classe"] == "indeterminada"


def test_confusion_matrix_uses_manual_labels_and_includes_uncovered():
    rows = [{"id": "x", "manual": "A", "predito": "A"},
            {"id": "y", "manual": "E", "predito": "indeterminada"}]
    result = matriz_confusao_vs_anotacao_manual(rows)
    assert result["n"] == 2
    assert result["concordantes"] == 1
    assert result["matriz"]["E"]["indeterminada"] == 1


def test_resultado_separa_passe_de_mecanismo_de_falha():
    ok = classificar(trace(status="ok", eta=0.9, se=0.05, passed=True), {"verdade": 0.9})
    assert ok["subclasse"] == "passe_correto" and ok["resultado"] == "correto"
    falha = classificar(trace(), {"verdade": 0.9})
    assert falha["resultado"] == "falha"
    indet = classificar({"saida": "{}", "traco": [], "verificador": {"passou": None}}, {})
    assert indet["resultado"] == "indeterminado"
    # E: o verificador reprovou, mas a resposta é defensável → o resultado é 'falha_de_rotulo', não falha do solver
    e = classificar(trace(status="ok", eta=0.89, se=0.13, passed=False), {"verdade": 0.9})
    assert e["classe"] == "E" and e["resultado"] == "falha_de_rotulo"
