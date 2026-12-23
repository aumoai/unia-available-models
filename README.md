# unia-available-models
Repository with current models supported by UNIA.

If any model is added to any JSON, be sure to run the script present in [langfuse_model_sync](./langfuse_model_sync/main.py).

If the model is custom (which means is not present on LiteLLM cost map), it's needed to add support for it in [langfuse_model_sync](./langfuse_model_sync/main.py).
## Tipo do modelo (`mode`)

Todos os modelos de um provedor ficam na mesma lista, `models`. O campo `mode` diz o que o modelo
gera:

| `mode` | O que é |
| --- | --- |
| ausente ou `chat` | Modelo de conversa |
| `image_generation` | Geração de imagem |
| `video_generation` | Geração de vídeo |

```json
{
  "displayName": "Imagen 4",
  "mode": "image_generation",
  "submodels": ["imagen-4.0-generate-001"],
  "max_input_tokens": null,
  "max_output_tokens": null,
  "input_cost_per_token": 0.0,
  "output_cost_per_token": 0.0,
  "supports_function_calling": false,
  "supports_vision": false,
  "status": "active"
}
```

O sync do catálogo do `platform-core` grava o `mode`. Os modelos de imagem e de vídeo aparecem com
esse rótulo em Modelos do workspace, onde são adicionados pelo botão "+ Modelos" como os outros, e
só são usados pela Geração de mídia dos agentes. Eles não aparecem nas listas de modelos do chat,
dos agentes e dos workflows.

Escreva sempre os limites (`null`) e os dois custos (`0.0` quando não há preço por token), mesmo num
modelo de mídia: o `aumo-saas-core` legado lê este arquivo e exige esses campos em todo item de
`models`. O preço de verdade é por imagem ou por segundo de vídeo e vem do cost map do LiteLLM.

**Ordem de publicação.** Uma versão do `platform-core` que não conhece o `mode` trata todo item de
`models` como modelo de conversa. Só publique um `models.json` com modelos de mídia em `models`
quando todos os ambientes que leem esse arquivo (dev, stg e prd) já tiverem a versão que conhece o
`mode`. O formato anterior, com as listas `image_models` e `video_models` à parte, continua aceito
pela versão nova.

### Imagem

O `submodel` é o nome que o LiteLLM usa em `image_generation` (`gpt-image-2`,
`imagen-4.0-generate-001`, `amazon.nova-canvas-v1:0`).

### Vídeo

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
