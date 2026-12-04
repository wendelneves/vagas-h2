#!/usr/bin/env python3
"""Envia posts (Markdown com front matter) para o WordPress como RASCUNHO.

Nunca publica: o usuário do bot é Colaborador e o script só manda status "draft".
Se já existe um post com o mesmo slug:
  - rascunho ou pendente -> atualiza o texto
  - publicado            -> não mexe (edite no WP Admin)

Uso:
  python etl/publicar_wp.py posts/panorama/2026-12-07.md [outro.md ...]
Variáveis de ambiente: WP_URL, WP_USER, WP_APP_PASSWORD
"""
import base64, json, os, sys, urllib.error, urllib.parse, urllib.request
from pathlib import Path

import markdown


def blocos_tabela(html):
    """Transforma cada tabela em bloco de tabela do WordPress (comentário wp:table + figure).

    Sem o comentário de bloco, o tema não carrega o estilo de tabela e as colunas ficam grudadas.
    O alinhamento vira classe, no formato que o editor de blocos espera.
    """
    abre = '<!-- wp:table {"hasFixedLayout":false,"className":"is-style-stripes"} -->\n<figure class="wp-block-table is-style-stripes"><table>'
    html = html.replace("<table>", abre).replace("</table>", "</table></figure>\n<!-- /wp:table -->")
    for lado in ("right", "center", "left"):
        html = html.replace(f' style="text-align: {lado};"', f' class="has-text-align-{lado}" data-align="{lado}"')
    return html


def ler_post(caminho):
    texto = Path(caminho).read_text(encoding="utf-8")
    if not texto.startswith("---\n"):
        sys.exit(f"{caminho}: falta o front matter (bloco entre linhas ---)")
    _, cab, corpo = texto.split("---\n", 2)
    meta = {}
    for linha in cab.strip().splitlines():
        k, _, v = linha.partition(":")
        meta[k.strip()] = v.strip()
    for k in ("titulo", "slug"):
        if not meta.get(k):
            sys.exit(f"{caminho}: front matter sem '{k}'")
    ids = lambda s: [int(x) for x in s.split(",") if x.strip()] if s else []
    return {
        "title": meta["titulo"],
        "slug": meta["slug"],
        "excerpt": meta.get("resumo", ""),
        "categories": ids(meta.get("categorias")),
        "tags": ids(meta.get("tags")),
        "content": blocos_tabela(markdown.markdown(corpo, extensions=["tables", "sane_lists"])),
        "status": "draft",
    }


class WP:
    def __init__(self):
        self.base = os.environ["WP_URL"].rstrip("/") + "/wp-json/wp/v2"
        cred = f"{os.environ['WP_USER']}:{os.environ['WP_APP_PASSWORD']}".encode()
        self.auth = "Basic " + base64.b64encode(cred).decode()

    def chamar(self, metodo, caminho, corpo=None):
        req = urllib.request.Request(
            self.base + caminho, method=metodo,
            data=json.dumps(corpo).encode() if corpo is not None else None,
            headers={"Authorization": self.auth, "Content-Type": "application/json",
                     "User-Agent": "vagas-h2-publicar/0.1"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read() or "null")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or "null")


def enviar(wp, caminho):
    post = ler_post(caminho)
    q = urllib.parse.urlencode({"slug": post["slug"], "status": "draft,pending,publish,future",
                                "_fields": "id,status,link", "nc": os.urandom(4).hex()})
    st, achados = wp.chamar("GET", f"/posts?{q}")
    if st != 200:
        sys.exit(f"{caminho}: erro ao procurar o slug (HTTP {st}): {achados}")
    if achados:
        atual = achados[0]
        if atual["status"] not in ("draft", "pending"):
            print(f"::warning::{caminho}: post {atual['id']} já está '{atual['status']}'; não alterado. Edite no WP Admin.")
            return
        st, r = wp.chamar("POST", f"/posts/{atual['id']}", post)
        acao = "atualizado"
    else:
        st, r = wp.chamar("POST", "/posts", post)
        acao = "criado"
    if st not in (200, 201):
        sys.exit(f"{caminho}: falhou (HTTP {st}): {r}")
    print(f"{caminho}: rascunho {acao} -> id {r['id']}, status {r['status']}")
    print(f"  revisar: {os.environ['WP_URL'].rstrip('/')}/wp-admin/post.php?post={r['id']}&action=edit")


def main():
    arquivos = [a for a in sys.argv[1:] if a.endswith(".md")]
    if not arquivos:
        print("nenhum post para enviar")
        return
    wp = WP()
    for a in arquivos:
        enviar(wp, a)


if __name__ == "__main__":
    main()
