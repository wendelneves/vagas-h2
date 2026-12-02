# Vagas H2: trabalho temporário nos EUA

Site: https://h2.wendelneves.com.br

Site estático e gratuito que mostra as vagas H-2A e H-2B publicadas pelo Departamento do Trabalho dos EUA,
com explicação honesta do programa e uma ferramenta para preparar candidaturas que o próprio usuário envia.

## Como funciona

- `etl/build_data.py` baixa uma vez por dia os feeds oficiais (`/zip/jo/AAAA-MM-DD` e `/zip/h2b/AAAA-MM-DD`
  em `api.seasonaljobs.dol.gov`), mantém só os campos úteis e grava `public/data/jobs.json` (~3,5 MB, ~650 KB compactado).
- `public/index.html` é a página: busca, filtros, estatísticas e o rascunho de candidatura rodam no navegador.
  Perfil do usuário e vagas marcadas ficam no `localStorage`; nada vai para servidor.
- `.github/workflows/atualizar-vagas.yml` roda o ETL todo dia e publica no GitHub Pages.

## Rodar localmente

```bash
python etl/build_data.py                    # baixa o feed do dia
# ou, com ZIPs já baixados:
python etl/build_data.py --local jo.zip h2b.zip
cd public && python -m http.server 8000
```

## Publicar

1. Crie um repositório no GitHub e envie estes arquivos.
2. Em Settings → Pages, escolha "GitHub Actions" como fonte.
3. Rode o workflow manualmente uma vez (Actions → Atualizar vagas → Run workflow).

## Decisões de propósito

- **Sem envio automático:** o site monta o e-mail e abre o app de e-mail do usuário; ele revisa e envia.
- **Limite sugerido de 15 candidaturas por dia** e aviso quando a experiência informada é menor que a pedida.
- **Salário H-2A separado:** algumas ordens publicam um salário menor só para trabalhadores H-2A; o site mostra o valor real e avisa.
- **Certificação:** o feed só traz a data do aviso de aceitação (Notice of Acceptance); a certificação final deve ser conferida no FLAG com o número do caso.

Fonte dos dados: https://seasonaljobs.dol.gov/feeds
