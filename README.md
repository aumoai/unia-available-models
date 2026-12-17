# unia-available-models
Repository with current models supported by UNIA.

If any model is added to any JSON, be sure to run the script present in [langfuse_model_sync](./langfuse_model_sync/main.py).

If the model is custom (which means is not present on LiteLLM cost map), it's needed to add support for it in [langfuse_model_sync](./langfuse_model_sync/main.py).
## Modelos de geração de imagem (`image_models`)

Modelos de imagem ficam numa lista à parte de cada provedor, `image_models`, ao lado de
`models` (mesmo formato de item: `displayName`, `submodels`, `status`, custos opcionais). A
lista `models` é só de modelos de conversa.

A separação existe porque o `aumo-saas-core` legado lê este mesmo arquivo: ele exige
`max_input_tokens`/`max_output_tokens` e os dois custos em todo item de `models`, e trataria um
modelo de imagem como modelo de chat. Ele não lê `image_models`. A plataforma nova (o sync do
catálogo do `platform-core`) lê as duas listas e grava os de `image_models` com o tipo
`image_generation`: eles não aparecem nas listas de modelos do chat e dos agentes, só em
Geração de imagem (organização, projeto e agente).

O `submodel` é o nome que o LiteLLM usa em `image_generation` (`gpt-image-2`,
`imagen-4.0-generate-001`, `amazon.nova-canvas-v1:0`); o preço por imagem vem do cost map do
LiteLLM, e `input_cost_per_token`/`output_cost_per_token` só entram quando ele os tem.

## Modelos de geração de vídeo (`video_models`)

Modelos de vídeo seguem a mesma regra, numa terceira lista do provedor, `video_models` (mesmo
formato de item). O sync do `platform-core` grava esses com o tipo `video_generation`: eles só
aparecem no seletor de modelo de vídeo da Geração de mídia (organização, workspace e agente).

O `submodel` é o nome que o LiteLLM usa em `video_generation` (`veo-3.1-generate-001` e
`veo-3.1-fast-generate-001` no Vertex AI). O Veo 2 e o Veo 3.0 (`veo-2.0-generate-001`,
`veo-3.0-generate-001`, `veo-3.0-fast-generate-001`) foram desligados pelo Google em 30/06/2026 e
ficam no catálogo como `shutdown`: chamados, o Vertex responde 404. Não há Sora: a
OpenAI desligou a Videos API e o `sora-2` em 24/09/2026. O preço é por segundo de vídeo e vem do cost map do LiteLLM
(`output_cost_per_second` ou `output_cost_per_video_per_second`). O Veo no Vertex só existe em
região: com a credencial em `global` (ou sem região), o model-gateway gera o vídeo em `us-central1`.

## Ciclo de vida dos modelos (`lifecycle`)

Cada modelo (grupo de `submodels`) pode ter um bloco `lifecycle` com a data em que o provedor da entrada o desliga. Sem o bloco, o modelo é ativo e sem data anunciada.

```json
"lifecycle": {
  "state": "deprecated",
  "shutdown_date": "2027-01-14",
  "announced_at": "2026-10-14",
  "replacement": "gpt-6-luna",
  "source_url": "https://developers.openai.com/api/docs/deprecations",
  "checked_at": "2026-12-10"
}
```

- `state`: `deprecated` (anunciado, ainda funciona), `legacy` (Bedrock: clientes novos não conseguem usar), `shutdown` (desligado) ou `redirected` (o provedor manda as chamadas para `redirects_to`).
- `shutdown_date` (AAAA-MM-DD, UTC): obrigatório em `deprecated`, `legacy` e `shutdown`. A partir dessa data a plataforma trata o modelo como inativo, mesmo com `status: active`.
- `source_url` e `checked_at`: obrigatórios; a página oficial do provedor e o dia em que foi conferida.
- `announced_at`, `replacement`, `redirects_to` e `note` são opcionais.

A data é a do provedor da entrada: o mesmo modelo morre em datas diferentes na Anthropic e no Bedrock. O bloco vale para todos os `submodels` do grupo; variantes com datas diferentes ficam em grupos separados.

```bash
python model_lifecycle.py check                 # schema, modelo vencido ainda active, datas da LiteLLM
python model_lifecycle.py set --file models.json --provider openai \
  --submodel gpt-5 --submodel gpt-5-2025-08-07 --state deprecated \
  --shutdown-date 2026-12-11 --replacement gpt-6.2-sol \
  --source-url https://developers.openai.com/api/docs/deprecations
python model_lifecycle.py discover --provider openai   # candidatos da LiteLLM fora do catálogo
python model_lifecycle.py add --file models.json --provider openai --provider-name OpenAI \
  --display-name "GPT 6.3 Sol" --submodel gpt-6.3-sol  # grupo novo com dados da LiteLLM
python -m unittest test_model_lifecycle
```

### Agente de verificação diária

A pasta [`agente/`](./agente/README.md) tem o workflow da plataforma AUMO que roda essas ferramentas uma vez por dia e propõe as mudanças num PR pelo `propose_pr.py` (sempre do branch `agente/catalogo-modelos`; o PR aberto é atualizado, não duplicado). O README da pasta explica como instalar em prd: token do GitHub, acesso à rede do sandbox, agente e agendamento.

`set` preserva a formatação do arquivo, separa os submodelos pedidos num grupo novo quando o grupo tem outros e marca `status: inactive` quando a data já passou. `check` sai com 1 em erro de schema ou modelo desligado ainda `active`; as datas da LiteLLM (`deprecation_date`) aparecem como "CONFERIR", porque a fonte oficial é a página do provedor.
