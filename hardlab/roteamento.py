MODELO_GPT_PILOTO = 'gpt-6.1-sol'


def rotulo_saida(modo):
    return f'{modo}-{MODELO_GPT_PILOTO}' if modo in {'codex', 'gpt-gemini'} else modo


def familia_piloto(modo, papel, n_solver):
    """Escolhe provedor para os pilotos internos sem chamar modelos."""
    if modo == 'gpt-gemini':
        if papel == 'autor':
            return 'codex'
        if papel == 'critico':
            return 'gemini'
        return ('codex', 'gemini')[(n_solver - 1) % 2]
    if modo == 'trio':
        return 'claude' if papel != 'solver' else ('claude', 'gemini')[n_solver % 2]
    if modo in {'codex', 'claude'}:
        return modo
    return 'claude' if papel != 'solver' or n_solver % 2 == 0 else 'codex'
