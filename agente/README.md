# Agente de catálogo de modelos

Workflow da plataforma AUMO que, uma vez por dia, confere nas páginas oficiais dos provedores
quais modelos deste catálogo foram ou serão desligados e quais modelos novos existem, grava as
mudanças com `model_lifecycle.py` e abre (ou atualiza) um pull request com `propose_pr.py`.
Nada entra sem revisão humana do PR.

| Arquivo | O que é |
| --- | --- |
| `instrucoes.md` | Instruções do agente (cole no campo de instruções). |
| `workflow.json` | Workflow para **Importar workflow** no Estúdio de IA: Início → Agente → Relatório. |

## Como instalar (prd, org interna da AUMO)

Feito uma vez, por quem tem papel de owner ou editor no projeto escolhido. Os nomes entre aspas
são os da tela.

### 1. Token do GitHub

1. No GitHub, crie um **fine-grained personal access token** (Settings → Developer settings →
   Personal access tokens → Fine-grained tokens), dono `aumoai`, **só** o repositório
   `aumoai/unia-available-models`, validade de até 1 ano, com:
   - Repository permissions → **Contents: Read and write**;
   - Repository permissions → **Pull requests: Read and write**;
   - Metadata: Read-only (vem junto).
   Anote quem criou e a data de expiração.
2. No projeto da plataforma, em **Variáveis** do workspace, crie a variável secreta
   `UNIA_MODELS_GITHUB_TOKEN` com o token.

Como validar: `curl -s -H "Authorization: Bearer <token>" https://api.github.com/repos/aumoai/unia-available-models | grep '"push": true'`.

### 2. Acesso à rede do sandbox

O sandbox precisa alcançar só o GitHub (o resto o agente lê pela ferramenta de leitura de página,
que não passa pelo sandbox):

- `github.com` (clone e push);
- `api.github.com` (abrir o PR);
- `raw.githubusercontent.com` (tabela de preços da LiteLLM, usada pelo `check` e pelo `add`).

Se a organização deixa o sandbox em "bloquear tudo", acrescente esses três como regra **Liberar**
de uso Sandbox em **Acesso à rede** da organização. No agente, use política própria só com eles.

### 3. Agente

Em **Agentes**, crie um agente:

- Nome: `Agente de catálogo de modelos`.
- Instruções: o conteúdo de `instrucoes.md`.
- Modelo: um modelo com ferramentas e raciocínio (ex.: Claude Sonnet 5.5 ou GPT-5.6 Sol), esforço
  médio ou alto. Temperatura baixa.
- Ferramentas:
  - **Busca na web**: habilitada (busca e leitura de página).
  - **Sandbox**: habilitado; em **Configurar credenciais**, `GITHUB_TOKEN` → variável
    `UNIA_MODELS_GITHUB_TOKEN`; acesso à rede com os três destinos acima.
  - Memória, conhecimento, MCP e integrações: desligados.
- Publique o agente.

Como validar: no chat, peça ao agente "Rode só os passos 1 e 2 e diga quantos ERRO e CONFERIR o
check mostrou". Ele precisa clonar o repositório e ler as páginas sem erro de rede.

### 4. Workflow e agendamento

1. Em **Estúdio de IA** → **Importar workflow**, escolha `workflow.json`.
2. No nó **Agente de catálogo de modelos**, selecione o agente criado no passo 3.
3. Rode uma vez pelo editor e confira o relatório na saída e o PR no GitHub (ou "sem mudanças hoje").
4. Publique o workflow.
5. Em **Agendamentos** do workflow, crie um agendamento diário às 07:00. A tela grava o fuso do
   navegador: com ele em São Paulo, o cron fica `CRON_TZ=America/Sao_Paulo 0 7 * * *`.

O agendamento roda com a identidade de quem o criou: essa pessoa precisa continuar com acesso ao
projeto e ao agente.

## Limites conhecidos

- **Até o release de 14 a 16/12, em prd o nó Agente roda pelo `/delegate`, com teto de 310 s.** A verificação inteira (clonar, ler as páginas, gravar e abrir o PR) pode passar disso. O release leva o nó Agente para o turno do chat (ledger R2 do ciclo `2026.12.14`), com prazo de 2 h. Até lá, teste em dev ou espere o release para agendar.
- **Memória:** deixe desligada no agente. Com ela ligada o agente ganha ferramentas que não usa (`memoria_*`, `glossario_definir`).

## Operação

- O PR sai sempre do branch `agente/catalogo-modelos`. Enquanto ele estiver aberto, as execuções
  seguintes o atualizam (o branch é refeito a partir da `main` a cada dia). Não faça commit nesse
  branch: ele é sobrescrito. Para ajustar uma proposta, faça merge e corrija noutro PR, ou feche o
  PR e deixe o agente propor de novo no dia seguinte.
- Quando o token expirar, o `propose_pr.py` falha com 401 e o relatório do workflow diz isso: gere
  outro (passo 1) e troque o valor da variável.
- O agente nunca faz merge, nunca muda preço e só grava data que está na página oficial do
  provedor da entrada. Data que só a LiteLLM informa vai para "Não mudei (conferir)" no PR.
