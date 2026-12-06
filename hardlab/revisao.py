"""Revisão humana dos julgamentos de relevância do X-M8 (o julgador original foi o agente).

Apresentação cega: o revisor vê consulta, critério, título e resumo; nunca o sistema de origem nem a nota do agente.
As notas humanas vão para `revisao-humana.csv` (append; vale a última por chave). `exportar_final` gera
`julgamentos-final.csv` (humano sobrepõe o agente), que o avaliar.py do experimento pode usar.
"""
import csv
import html
import json
import random
import time
from pathlib import Path

E = lambda x: html.escape("" if x is None else str(x))


def kappa(a, b):
    """κ de Cohen (não ponderado) entre duas listas de rótulos."""
    n = len(a)
    if n == 0:
        return float("nan")
    cats = sorted(set(a) | set(b))
    po = sum(x == y for x, y in zip(a, b)) / n
    pe = sum((a.count(k) / n) * (b.count(k) / n) for k in cats)
    return 1.0 if pe == 1 else (po - pe) / (1 - pe)


class Revisao:
    def __init__(self, pasta, canal=None):
        """canal=None: revisão humana. Outro canal (ex.: 'hermes2', 2ª passada cega do agente) grava em arquivos próprios."""
        if canal is not None and not (canal.isalnum() and canal != "humano"):
            raise ValueError(f"canal inválido: {canal!r}")
        self.canal = canal
        self.p = Path(pasta)
        self.q = "" if self.p.name == "X-M8-busca" else f"?exp={self.p.name}"
        arq = sorted(self.p.glob("execucoes/*/pool-cego.json"))[-1]  # a execução que gerou o pool (001 no X-M8, 002 no X-M8b)
        self.pool = {x["chave"]: x for x in json.loads(arq.read_text())}
        self.consultas = {q["id"]: q for q in json.loads((self.p / "consultas.json").read_text())}
        self.agente = {r["chave"]: int(r["nota"]) for r in csv.DictReader(open(self.p / "julgamentos.csv"))}
        self.arq = self.p / ("revisao-humana.csv" if canal is None else f"revisao-{canal}.csv")
        # nº de sistemas que trouxeram o item no top-5 (discordância entre sistemas); calculado aqui, nunca exibido
        self.consenso = {k: 1 for k in self.pool}
        rk_f, ch_f = arq.parent / "rankings.json", arq.parent / "chave-pool.json"
        if rk_f.exists() and ch_f.exists():
            rk, ch = json.loads(rk_f.read_text())["rankings"], json.loads(ch_f.read_text())
            self.consenso = {k: sum(ch[k] in lst[:5] for lst in rk.get(self.pool[k]["consulta"], {}).values()) for k in self.pool}

    def humano(self):
        out = {}
        if self.arq.exists():
            for r in csv.DictReader(open(self.arq)):
                out[r["chave"]] = int(r["nota"])
        return out

    def amostra(self, por_nota=1, semente=0):
        """Por consulta, até `por_nota` itens de cada célula (nota do agente × nº de sistemas: 0/1/≥2); embaralhada."""
        rnd = random.Random(semente)
        out = []
        for q in sorted({k.split("-")[0] for k in self.pool}):
            for g in (0, 1, 2):
                for s in (0, 1, 2):
                    ks = sorted(k for k in self.pool if k.startswith(q + "-") and self.agente.get(k) == g
                                and min(self.consenso[k], 2) == s)
                    out += rnd.sample(ks, min(por_nota, len(ks)))
        rnd.shuffle(out)
        return out

    def salvar(self, chave, nota, revisor):
        if chave not in self.pool:
            raise ValueError(f"chave desconhecida: {chave}")
        if not (isinstance(nota, int) or str(nota).isdigit()) or int(nota) not in (0, 1, 2):
            raise ValueError("nota deve ser 0, 1 ou 2")
        novo = not self.arq.exists()
        with open(self.arq, "a", newline="") as f:
            w = csv.writer(f)
            if novo:
                w.writerow(["chave", "nota", "revisor", "quando"])
            w.writerow([chave, int(nota), revisor, time.strftime("%Y-%m-%dT%H:%M:%S%z")])

    def concordancia(self):
        h = self.humano()
        ks = sorted(h)
        a, b = [self.agente[k] for k in ks], [h[k] for k in ks]
        return {"n": len(ks), "iguais": sum(x == y for x, y in zip(a, b)), "kappa": kappa(a, b) if ks else None}

    def discordancias(self):
        h = self.humano()
        return sorted(k for k in h if h[k] != self.agente[k])

    def exportar_final(self):
        h = self.humano()
        f = self.p / ("julgamentos-final.csv" if self.canal is None else f"julgamentos-final-{self.canal}.csv")
        with open(f, "w", newline="") as fh:
            w = csv.writer(fh); w.writerow(["chave", "consulta", "nota", "julgador"])
            for k, x in self.pool.items():
                w.writerow([k, x["consulta"], h.get(k, self.agente[k]), (self.canal or "humano") if k in h else "hermes-cego"])
        return f

    def pagina_item(self, chave):
        x = self.pool[chave]
        q = self.consultas[x["consulta"]]
        h = self.humano()
        atual = h.get(chave)
        am = self.amostra()
        feitos = sum(1 for k in am if k in h)
        botoes = "".join(f'<button type="submit" name="nota" value="{g}" aria-keyshortcuts="{g}" '
                         f'aria-pressed="{"true" if atual == g else "false"}">{nome}<kbd>tecla {g}</kbd></button>'
                         for g, nome in ((0, "irrelevante"), (1, "parcial"), (2, "relevante")))
        atalho = ("<script>document.addEventListener('keydown',e=>{if(e.target.tagName==='INPUT'||e.ctrlKey||e.metaKey||e.altKey)return;"
                  "const b=document.querySelector('button[name=nota][value=\"'+e.key+'\"]');if(b){e.preventDefault();b.click()}})</script>")
        return (f'<p class="sub">{feitos} de {len(am)} da amostra revisados · <a href="/revisao{E(self.q)}">voltar à lista</a></p>'
                f'<div class="item-rev"><div class="estado">Consulta {E(q["id"])}</div><h2 style="margin-top:4px">{E(q["consulta"])}</h2>'
                f'<div class="criterio"><strong>Relevante se:</strong> {E(q["relevante_se"])}</div>'
                f"<h3>{E(x['titulo'])}</h3><p>{E(x['resumo'])}</p>"
                f'<form method="post" action="/revisao/{E(chave)}{E(self.q)}"><div class="notas">{botoes}</div>'
                f'<label class="estado">revisor <input name="revisor" value="felipe" size="10"></label></form></div>{atalho}')

    def proximo(self):
        h = self.humano()
        return next((k for k in self.amostra() if k not in h), None) or next((k for k in sorted(self.pool) if k not in h), None)

    def pagina_lista(self, filtro="amostra", consulta=None):
        h = self.humano()
        if filtro == "consulta":
            ks = sorted(k for k in self.pool if k.startswith(f"{consulta}-"))
        elif filtro == "discordancia":
            if not h:
                return "<p>nenhum item revisado ainda: as discordâncias só aparecem depois da passada cega.</p>"
            ks = self.discordancias()
        elif filtro == "todos":
            ks = sorted(self.pool)
        else:
            ks = self.amostra()
        c = self.concordancia()
        kap = "" if c["kappa"] is None else f" · κ = {c['kappa']:.2f}".replace(".", ",")
        am = self.amostra()
        prox = self.proximo() if filtro == "amostra" else None
        comecar = (f'<a class="acao" href="/revisao/{E(prox)}{E(self.q)}">Revisar o próximo item →</a>' if prox
                   else '<p class="feito">Amostra inteira revisada.</p>' if filtro == "amostra" else "")
        sep = "&" if self.q else "?"
        filtros = ([(f"/revisao{self.q}", "amostra estratificada"), (f"/revisao{self.q}{sep}filtro=todos", "todos"),
                    (f"/revisao{self.q}{sep}filtro=discordancia", "discordâncias")]
                   + [(f"/revisao{self.q}{sep}filtro=consulta&consulta={q}", q) for q in sorted(self.consultas)])
        conc = (f'<div><b>{c["iguais"]} de {c["n"]}</b><small>iguais à nota do agente{kap}</small></div>' if c["n"]
                else '<div><b>–</b><small>a concordância com o agente aparece depois da primeira nota</small></div>')
        topo = (f'{comecar}<div class="espera"><div><b>{sum(1 for k in am if k in h)} de {len(am)}</b><small>itens da amostra revisados</small></div>'
                f'{conc}<div><b>{len(h)} de {len(self.pool)}</b><small>do conjunto inteiro</small></div></div>'
                '<div class="filtros">' + "".join(f'<a href="{E(u)}">{E(n)}</a>' for u, n in filtros) + "</div>")
        linhas = [(f'<a href="/revisao/{E(k)}{E(self.q)}">{E(k)}</a>', E(self.pool[k]["titulo"][:110]),
                   '<span class="feito">revisado</span>' if k in h else "") for k in ks]
        corpo = "".join(f"<tr><td>{a}</td><td>{b}</td><td>{c_}</td></tr>" for a, b, c_ in linhas)
        return topo + f'<table><thead><tr><th>item</th><th>título</th><th>situação</th></tr></thead><tbody>{corpo}</tbody></table>'
