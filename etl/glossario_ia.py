#!/usr/bin/env python3
"""Camada de IA do glossário.

Lê glossarios/<funcao>/termos.json (gerado por glossario_extrair.py), pede ao Claude a
tradução PT/ES, frases de exemplo e perguntas prováveis de entrevista, e grava:
  glossarios/<funcao>/glossario.json   (dados, para o site usar depois)
  glossarios/<funcao>/glossario.md     (versão legível, para revisar no pull request)

Nada aqui é publicado direto: o workflow abre um PR e o Wendel revisa.

Modo incremental: se glossario.json já existe, os termos revisados são preservados como estão.
Só termos novos (que ainda não estão no glossário nem nos descartados) vão para a IA e entram
marcados com "revisado": false. Se não houver termo novo, nada é alterado e nenhum PR é aberto.

Uso:
  ANTHROPIC_API_KEY=... python etl/glossario_ia.py --funcao operador-maquina-agricola
  python etl/glossario_ia.py --funcao operador-maquina-agricola --dry-run   # mostra o prompt, não chama a API
"""
import argparse, datetime as dt, json, os, sys, time, urllib.error, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
API = "https://api.anthropic.com/v1/messages"
MODELO = os.environ.get("GLOSSARIO_MODELO", "claude-sonnet-5-5")

SISTEMA = """Você prepara material de estudo de idiomas para brasileiros que vão se candidatar a vagas
de trabalho temporário agrícola (visto H-2A) nos EUA. O leitor fala português do Brasil, tem pouco
ou nenhum inglês e vai trabalhar ao lado de colegas que falam espanhol (em geral mexicano).

Regras:
- Português do Brasil simples, como se fala no campo. Espanhol latino-americano (de preferência
  mexicano) usado em fazendas dos EUA; quando o termo de campo for diferente do espanhol formal, use o de campo.
- Frases curtas, concretas, do dia a dia da fazenda. Nada de linguagem de curso ou de marketing.
- Não invente fatos sobre salário, visto, leis ou empregadores. Não prometa vaga nem visto.
- Se um termo da lista for genérico demais, ambíguo ou ruído de formulário, coloque em "descartados"
  com o motivo, em vez de forçar uma tradução.
- Se não tiver certeza de uma tradução, diga isso no campo "nota" para o revisor humano conferir.
- Singular e plural (ou forma com -ing) do mesmo termo viram UM item: "en" fica na forma base e
  "variantes" lista todas as formas da lista (ex.: en "combine", variantes ["combine", "combines"];
  en "operate", variantes ["operate", "operating"]).
- Pronúncia: só dê dica se tiver certeza, aproximando o inglês americano com letras do português e a
  sílaba forte em maiúsculas (ex.: tractor = "TRÉC-ter"). Na dúvida, não dê.
- Notas sérias e úteis: nada de piada, duplo sentido ou "falso cognato" forçado.
- Prefira o termo mais comum no campo mexicano e evite regionalismos que confundem
  (ex.: combine = "cosechadora", não "combinada")."""

TOOL_GLOSSARIO = {
    "name": "salvar_glossario",
    "description": "Salva o glossário revisável da função.",
    "input_schema": {
        "type": "object",
        "properties": {
            "termos": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "en": {"type": "string", "description": "termo em inglês na forma base"},
                        "variantes": {"type": "array", "items": {"type": "string"}, "description": "todas as formas da lista que este item cobre"},
                        "pt": {"type": "string"},
                        "es": {"type": "string"},
                        "categoria": {"type": "string", "enum": ["máquinas e implementos", "tarefas", "cultivos e materiais", "segurança e manutenção", "geral"]},
                        "exemplo_en": {"type": "string", "description": "frase curta de uso real; pode adaptar o exemplo real dado"},
                        "exemplo_pt": {"type": "string"},
                        "exemplo_es": {"type": "string"},
                        "nota": {"type": "string", "description": "falso cognato, dica de pronúncia ou dúvida para o revisor; vazio se não houver"},
                    },
                    "required": ["en", "variantes", "pt", "es", "categoria", "exemplo_en", "exemplo_pt", "exemplo_es", "nota"],
                },
            },
            "descartados": {
                "type": "array",
                "items": {"type": "object", "properties": {"en": {"type": "string"}, "motivo": {"type": "string"}}, "required": ["en", "motivo"]},
            },
        },
        "required": ["termos", "descartados"],
    },
}

TOOL_ENTREVISTA = {
    "name": "salvar_entrevista",
    "description": "Salva perguntas prováveis de entrevista por telefone ou WhatsApp com o recrutador.",
    "input_schema": {
        "type": "object",
        "properties": {
            "perguntas": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "pergunta_en": {"type": "string"},
                        "pergunta_pt": {"type": "string"},
                        "pergunta_es": {"type": "string"},
                        "resposta_modelo_en": {"type": "string", "description": "resposta curta e honesta; tudo que depende da experiência do candidato vai entre [colchetes]"},
                        "resposta_modelo_pt": {"type": "string"},
                        "dica": {"type": "string", "description": "o que o recrutador quer saber; nunca sugerir mentir sobre experiência"},
                    },
                    "required": ["pergunta_en", "pergunta_pt", "pergunta_es", "resposta_modelo_en", "resposta_modelo_pt", "dica"],
                },
            }
        },
        "required": ["perguntas"],
    },
}


def chamar(tool, prompt, max_tokens):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        sys.exit("ANTHROPIC_API_KEY não definida")
    body = json.dumps({
        "model": MODELO,
        "max_tokens": max_tokens,
        "system": SISTEMA,
        "tools": [tool],
        # Este modelo não aceita tool_choice "tool"/"any"; com "auto" o prompt pede a ferramenta
        # e o código confere se ela foi usada.
        "tool_choice": {"type": "auto"},
        "messages": [{"role": "user", "content": prompt}],
    }).encode()
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    for tentativa in range(4):
        try:
            req = urllib.request.Request(API, data=body, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=600) as r:
                resp = json.loads(r.read())
            break
        except urllib.error.HTTPError as e:
            detalhe = e.read().decode(errors="replace")[:500]
            if e.code in (429, 500, 502, 503, 529) and tentativa < 3:
                print(f"API {e.code}, tentando de novo em {30 * (tentativa + 1)} s", file=sys.stderr)
                time.sleep(30 * (tentativa + 1))
                continue
            sys.exit(f"erro da API {e.code}: {detalhe}")
    if resp.get("stop_reason") == "max_tokens":
        sys.exit("resposta cortada (max_tokens); aumente o limite ou reduza --top")
    uso = resp.get("usage", {})
    print(f"{tool['name']}: {uso.get('input_tokens')} tokens de entrada, {uso.get('output_tokens')} de saída", file=sys.stderr)
    for b in resp["content"]:
        if b["type"] == "tool_use" and b["name"] == tool["name"]:
            return b["input"], uso
    texto = " ".join(b.get("text", "") for b in resp["content"] if b["type"] == "text")[:500]
    sys.exit(f"o modelo não usou a ferramenta {tool['name']}; resposta: {texto}")


def norm(x):
    """Chave para casar formas: minúsculas e sem 's' final em cada palavra."""
    return " ".join(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in x.lower().split())


def conhecidos(g):
    k = set()
    for t in g["termos"]:
        k |= {norm(v) for v in [t["en"], *t.get("variantes", [])]}
    k |= {norm(d["en"]) for d in g["descartados"]}
    return k


def prompt_glossario(base, existentes=None):
    linhas = [f"- {t['termo']}  (em {t['empregadores']} empregadores)  exemplo real: {t['exemplo_real'] or '—'}" for t in base["termos"]]
    extra = ""
    if existentes:
        extra = ("\n\nO glossário já tem estes termos revisados; não repita nenhum deles nem variantes deles: "
                 + ", ".join(existentes) + ".")
    return (
        f"Função: {base['nome']} (vagas H-2A).\n"
        f"Termos extraídos automaticamente do campo de tarefas de {base['ordens_analisadas']} ordens de trabalho "
        f"do Departamento do Trabalho dos EUA, do mais para o menos frequente:\n\n" + "\n".join(linhas) +
        "\n\nMonte o glossário com esses termos, na mesma ordem, com o termo em inglês na forma base; "
        "junte singular/plural num item só. Responda apenas chamando a ferramenta salvar_glossario, sem texto antes." + extra
    )


def prompt_entrevista(base, termos):
    principais = ", ".join(t["en"] for t in termos[:40])
    return (
        f"Função: {base['nome']} (vagas H-2A). Vocabulário mais comum nas vagas: {principais}.\n\n"
        "Liste de 12 a 15 perguntas que um recrutador ou fazendeiro americano costuma fazer numa entrevista curta "
        "por telefone ou WhatsApp para essa função (experiência com tratores e implementos, GPS/piloto automático, "
        "manutenção básica, carteira de motorista, disponibilidade de datas, trabalho em equipe, horas longas na safra). "
        "Respostas-modelo curtas, em inglês simples que um iniciante consiga falar. "
        "Toda afirmação sobre experiência ou habilidade do candidato vai entre [colchetes], para ele adaptar. "
        "Nada de queixa na resposta. Não trate hora extra como garantida: a lei federal (FLSA) isenta o trabalho "
        "agrícola de hora extra e só alguns estados exigem; oriente a perguntar as horas garantidas e conferir no contrato. "
        "Responda apenas chamando a ferramenta salvar_entrevista, sem texto antes."
    )


def rotulo(t):
    outras = [v for v in t.get("variantes", []) if v.lower() != t["en"].lower()]
    return t["en"] + (f" ({', '.join(outras)})" if outras else "")


def para_markdown(g):
    m = [
        f"# Glossário: {g['nome']}",
        "",
        "> **Material de estudo**, não é curso. Gerado a partir das vagas H-2A do Departamento do Trabalho dos EUA "
        f"(feed de {g['feed']}, {g['ordens_analisadas']} ordens) com ajuda de IA ({g['modelo']}) e **revisado por uma pessoa** antes de publicar.",
        "",
    ]
    novos = [t for t in g["termos"] if not t.get("revisado")]
    if novos and len(novos) < len(g["termos"]):
        m += [f"> 🆕 {len(novos)} termos novos nesta rodada, ainda não revisados.", ""]
    cats = []
    misto = any(t.get("revisado") for t in g["termos"])
    for t in g["termos"]:
        if t["categoria"] not in cats:
            cats.append(t["categoria"])
    for c in cats:
        m += [f"## {c.capitalize()}", "", "| Inglês | Português | Espanhol |", "|---|---|---|"]
        m += [f"| {'🆕 ' if misto and not t.get('revisado') else ''}**{rotulo(t)}** | {t['pt']} | {t['es']} |" for t in g["termos"] if t["categoria"] == c]
        m.append("")
    m += ["## Frases de exemplo", ""]
    for t in g["termos"]:
        m += [f"**{rotulo(t)}**", f"- 🇺🇸 {t['exemplo_en']}", f"- 🇧🇷 {t['exemplo_pt']}", f"- 🇲🇽 {t['exemplo_es']}"]
        if t.get("nota"):
            m.append(f"- 📝 {t['nota']}")
        m.append("")
    m += ["## Perguntas prováveis na entrevista", ""]
    for i, p in enumerate(g["perguntas"], 1):
        m += [
            f"### {i}. {p['pergunta_en']}",
            f"- 🇧🇷 {p['pergunta_pt']}",
            f"- 🇲🇽 {p['pergunta_es']}",
            f"- Resposta-modelo: *{p['resposta_modelo_en']}*",
            f"- Em português: {p['resposta_modelo_pt']}",
            f"- 💡 {p['dica']}",
            "",
        ]
    if g["descartados"]:
        m += ["<details><summary>Termos descartados pela IA (conferir)</summary>", ""]
        m += [f"- **{d['en']}**: {d['motivo']}" for d in g["descartados"]]
        m += ["", "</details>", ""]
    return "\n".join(m)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--funcao", required=True)
    ap.add_argument("--top", type=int, default=60, help="quantos termos de termos.json mandar para a IA")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    pasta = ROOT / "glossarios" / a.funcao
    base = json.loads((pasta / "termos.json").read_text(encoding="utf-8"))
    base["termos"] = base["termos"][: a.top]

    arq = pasta / "glossario.json"
    atual = json.loads(arq.read_text(encoding="utf-8")) if arq.exists() else None

    if atual:
        k = conhecidos(atual)
        base["termos"] = [t for t in base["termos"] if norm(t["termo"]) not in k]
        if not base["termos"]:
            print("nenhum termo novo; glossário mantido como está")
            return

    existentes = [t["en"] for t in atual["termos"]] if atual else None
    if a.dry_run:
        print(SISTEMA, "\n\n---\n\n", prompt_glossario(base, existentes))
        return

    agora = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    if atual:
        gl, uso = chamar(TOOL_GLOSSARIO, prompt_glossario(base, existentes), 16000)
        k = conhecidos(atual)
        novos = [{**t, "revisado": False} for t in gl["termos"]
                 if not any(norm(v) in k for v in [t["en"], *t.get("variantes", [])])]
        desc = [{**d, "revisado": False} for d in gl["descartados"] if norm(d["en"]) not in k]
        if not novos and not desc:
            print("a IA não trouxe nada novo; glossário mantido como está")
            return
        out = {
            **atual,
            "feed": base["feed"],
            "ordens_analisadas": base["ordens_analisadas"],
            "modelo": MODELO,
            "gerado_em": agora,
            "revisado": False,
            "termos": atual["termos"] + novos,
            "descartados": atual["descartados"] + desc,
            "ultima_rodada": {"novos": len(novos), "descartados": len(desc),
                              "tokens": {"entrada": uso.get("input_tokens") or 0, "saida": uso.get("output_tokens") or 0}},
        }
    else:
        gl, uso1 = chamar(TOOL_GLOSSARIO, prompt_glossario(base), 32000)
        en, uso2 = chamar(TOOL_ENTREVISTA, prompt_entrevista(base, gl["termos"]), 8000)
        out = {
            "funcao": a.funcao,
            "nome": base["nome"],
            "rotulo": "material de estudo",
            "feed": base["feed"],
            "ordens_analisadas": base["ordens_analisadas"],
            "modelo": MODELO,
            "gerado_em": agora,
            "revisado": False,
            "termos": [{**t, "revisado": False} for t in gl["termos"]],
            "descartados": gl["descartados"],
            "perguntas": en["perguntas"],
            "ultima_rodada": {"novos": len(gl["termos"]), "descartados": len(gl["descartados"]),
                              "tokens": {"entrada": (uso1.get("input_tokens") or 0) + (uso2.get("input_tokens") or 0),
                                         "saida": (uso1.get("output_tokens") or 0) + (uso2.get("output_tokens") or 0)}},
        }
    arq.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (pasta / "glossario.md").write_text(para_markdown(out), encoding="utf-8")
    r = out["ultima_rodada"]
    print(f"{r['novos']} termos novos, {r['descartados']} descartados; total {len(out['termos'])} termos → {pasta}")


if __name__ == "__main__":
    main()
