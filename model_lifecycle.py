#!/usr/bin/env python3
"""Ciclo de vida dos modelos dos models JSON da UNIA: quando o provedor os desliga.

Cada modelo (grupo de `submodels`) pode ter um bloco `lifecycle`:

    "lifecycle": {
      "state": "deprecated",            # deprecated | legacy | shutdown | redirected
      "shutdown_date": "2027-01-14",    # dia em que o provedor desliga (UTC)
      "announced_at": "2026-10-14",     # opcional: quando o provedor anunciou
      "replacement": "gpt-6-luna",      # opcional: substituto recomendado pelo provedor
      "redirects_to": "gemini-4-carbon",  # obrigatório em `redirected`
      "source_url": "https://developers.openai.com/api/docs/deprecations",
      "checked_at": "2026-12-10",       # quando a fonte foi conferida
      "note": "..."                     # opcional, em pt-BR
    }

Sem o bloco, o modelo é ativo e sem data anunciada. O bloco vale para todos os
`submodels` do grupo; variantes com datas diferentes ficam em grupos separados (`set`
separa sozinho). A data é a do provedor da entrada: o mesmo modelo pode morrer em datas
diferentes na Anthropic e no Bedrock.

A partir de `shutdown_date` o modelo fica indisponível: a plataforma o trata como
inativo mesmo com `status: active`, e `check` exige `status: inactive` e
`state: shutdown`.

Uso:
    python model_lifecycle.py check [arquivos...] [--json] [--today AAAA-MM-DD]
    python model_lifecycle.py set --file models.json --provider openai \\
        --submodel gpt-5 --submodel gpt-5-2025-08-07 --state deprecated \\
        --shutdown-date 2026-12-11 --replacement gpt-6.2-sol \\
        --source-url https://developers.openai.com/api/docs/deprecations
    python model_lifecycle.py discover [arquivos...] [--provider openai]
    python model_lifecycle.py add --file models.json --provider anthropic \\
        --display-name "Claude Opus 6" --submodel claude-opus-6

`check` também compara com o `deprecation_date` do cost map da LiteLLM (sem rede com
`--litellm-file` ou `--no-litellm`). Saída: 0 sem erro; 1 erro de schema ou modelo
vencido ainda ativo; 2 erro de uso/rede. Avisos não mudam a saída.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from validate_litellm_prices import (
    DEFAULT_SKIP_PROVIDERS,
    LITELLM_PRICING_URL,
    LITELLM_PROVIDERS,
    build_index,
    load_json,
    resolve,
)

DEFAULT_FILES = ["models.json", "models_aws.json", "models_bees.json"]
STATES = ("deprecated", "legacy", "shutdown", "redirected")
LIFECYCLE_KEYS = {
    "state",
    "shutdown_date",
    "announced_at",
    "replacement",
    "redirects_to",
    "source_url",
    "checked_at",
    "note",
}
DATE_KEYS = ("shutdown_date", "announced_at", "checked_at")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# --- Leitura com posição no texto ----------------------------------------------------


@dataclass
class ModelSpan:
    """Um modelo de `providers[*].models[*]` e onde ele está no texto."""

    provider: str
    index: int  # posição dentro de `models` do provedor
    provider_index: int  # posição do provedor em `providers`
    start: int  # posição do `{`
    end: int  # posição logo depois do `}`
    data: dict = field(default_factory=dict)


def _skip_string(text: str, pos: int) -> int:
    """Posição logo depois da string que começa em `text[pos] == '"'`."""
    pos += 1
    while text[pos] != '"':
        pos += 2 if text[pos] == "\\" else 1
    return pos + 1


def model_spans(text: str) -> list[ModelSpan]:
    """Modelos na ordem do documento, com o trecho de cada um.

    O texto é varrido uma vez: a pilha guarda o caminho (objeto/lista e a chave que levou
    até ele) e um objeto em `providers -> [i] -> models -> [j]` vira um `ModelSpan`.
    """
    data = json.loads(text)
    stack: list[tuple[str, str | None]] = []  # (tipo, chave do pai)
    pending_key: str | None = None
    spans: list[ModelSpan] = []
    starts: list[int] = []
    provider_index = -1
    model_counts: dict[int, int] = {}
    pos = 0
    while pos < len(text):
        char = text[pos]
        if char == '"':
            end = _skip_string(text, pos)
            after = text[end:].lstrip()
            if stack and stack[-1][0] == "obj" and after.startswith(":"):
                pending_key = json.loads(text[pos:end])
            pos = end
            continue
        if char in "{[":
            kind = "obj" if char == "{" else "arr"
            key = pending_key if stack and stack[-1][0] == "obj" else None
            path = [k for _, k in stack] + [key]
            if kind == "obj" and len(stack) == 2 and path[1] == "providers":
                provider_index += 1
            if kind == "obj" and len(stack) == 4 and path[1] == "providers" and path[3] == "models":
                starts.append(pos)
            stack.append((kind, key))
            pending_key = None
        elif char in "}]":
            kind, _ = stack.pop()
            if kind == "obj" and len(stack) == 4 and stack[1][1] == "providers" and stack[3][1] == "models":
                start = starts.pop()
                count = model_counts.get(provider_index, 0)
                model_counts[provider_index] = count + 1
                provider = data["providers"][provider_index]
                spans.append(
                    ModelSpan(
                        provider=provider["base_model_name"],
                        index=count,
                        provider_index=provider_index,
                        start=start,
                        end=pos + 1,
                        data=provider["models"][count],
                    )
                )
        pos += 1
    return spans


# --- Validação ----------------------------------------------------------------------


@dataclass
class Finding:
    level: str  # error | warning | info
    file: str
    provider: str
    submodels: list[str]
    message: str


def _parse_date(value: object) -> dt.date | None:
    if not isinstance(value, str) or not _DATE.match(value):
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        return None


def lifecycle_errors(lifecycle: object) -> list[str]:
    """Problemas de schema do bloco `lifecycle` (vazio: válido)."""
    if not isinstance(lifecycle, dict):
        return ["lifecycle precisa ser um objeto"]
    errors = [f"campo desconhecido: {key}" for key in sorted(set(lifecycle) - LIFECYCLE_KEYS)]
    state = lifecycle.get("state")
    if state not in STATES:
        errors.append(f"state precisa ser um de {', '.join(STATES)}")
    for key in DATE_KEYS:
        if key in lifecycle and _parse_date(lifecycle[key]) is None:
            errors.append(f"{key} precisa ser uma data AAAA-MM-DD")
    for key in ("source_url", "checked_at"):
        if not lifecycle.get(key):
            errors.append(f"{key} é obrigatório")
    source = lifecycle.get("source_url")
    if isinstance(source, str) and not source.startswith("https://"):
        errors.append("source_url precisa começar com https://")
    if state == "shutdown" and not lifecycle.get("shutdown_date"):
        errors.append("state shutdown precisa de shutdown_date")
    if state == "redirected" and not lifecycle.get("redirects_to"):
        errors.append("state redirected precisa de redirects_to")
    if state in {"deprecated", "legacy"} and not lifecycle.get("shutdown_date"):
        errors.append(f"state {state} precisa de shutdown_date")
    for key in ("replacement", "redirects_to", "note"):
        if key in lifecycle and not (isinstance(lifecycle[key], str) and lifecycle[key].strip()):
            errors.append(f"{key} precisa ser texto")
    return errors


def is_shut_down(lifecycle: dict | None, today: dt.date) -> bool:
    """Desligado pelo provedor: `state: shutdown` ou `shutdown_date` já chegou."""
    if not lifecycle:
        return False
    if lifecycle.get("state") == "shutdown":
        return True
    shutdown = _parse_date(lifecycle.get("shutdown_date"))
    return shutdown is not None and shutdown <= today


def check_file(
    path: str, today: dt.date, index: dict | None, warn_days: int = 30
) -> list[Finding]:
    text = Path(path).read_text(encoding="utf-8")
    name = Path(path).name
    findings: list[Finding] = []
    for span in model_spans(text):
        model = span.data
        submodels = list(model.get("submodels") or [])
        lifecycle = model.get("lifecycle")
        status = model.get("status")

        def add(level: str, message: str, subs: list[str] = submodels) -> None:
            findings.append(Finding(level, name, span.provider, subs, message))

        if lifecycle is not None:
            for error in lifecycle_errors(lifecycle):
                add("error", error)
        if isinstance(lifecycle, dict) and is_shut_down(lifecycle, today):
            if status == "active":
                add("error", f"desligado pelo provedor em {lifecycle.get('shutdown_date')}, mas ainda active")
            if lifecycle.get("state") != "shutdown":
                add("warning", "shutdown_date já passou: state deveria ser shutdown")
        elif isinstance(lifecycle, dict) and status == "active":
            shutdown = _parse_date(lifecycle.get("shutdown_date"))
            if shutdown is not None and (shutdown - today).days <= warn_days:
                add("warning", f"desliga em {shutdown.isoformat()} ({(shutdown - today).days} dias)")
        if index is None or status != "active" or span.provider in DEFAULT_SKIP_PROVIDERS:
            continue
        providers = LITELLM_PROVIDERS.get(span.provider)
        if not providers:
            continue
        ours = _parse_date((lifecycle or {}).get("shutdown_date")) if isinstance(lifecycle, dict) else None
        for submodel in submodels:
            hit = resolve(index, providers, submodel)
            theirs = _parse_date(hit[1].get("deprecation_date")) if hit else None
            if theirs is None:
                continue
            if ours is None:
                add("info", f"LiteLLM informa desligamento em {theirs.isoformat()} ({hit[0]}); conferir na fonte", [submodel])
            elif ours != theirs:
                add("info", f"LiteLLM informa {theirs.isoformat()} ({hit[0]}), catálogo {ours.isoformat()}", [submodel])
    return findings


# --- Escrita preservando a formatação -------------------------------------------------


def _indent_of(text: str, pos: int) -> str:
    line_start = text.rfind("\n", 0, pos) + 1
    return text[line_start:pos] if text[line_start:pos].strip() == "" else ""


def _render(value: object, indent: str) -> str:
    """JSON com 2 espaços, como os arquivos, continuando na indentação `indent`."""
    return json.dumps(value, indent=2, ensure_ascii=False).replace("\n", "\n" + indent)


def _with_key(model_text: str, key: str, value: object) -> str:
    """O objeto `model_text` (de `{` a `}`) com `key` trocado, ou acrescentado no fim."""
    inner = re.search(r'\n(\s*)"', model_text)
    if inner is None:
        raise SystemExit("modelo em uma linha só: formatação não suportada")
    child_indent = inner.group(1)
    rendered = _render(value, child_indent)
    existing = re.search(rf'\n{re.escape(child_indent)}"{re.escape(key)}"\s*:\s*', model_text)
    if existing:
        value_start = existing.end()
        _, value_end = json.JSONDecoder().raw_decode(model_text, value_start)
        return model_text[:value_start] + rendered + model_text[value_end:]
    closing = model_text.rfind("}")
    closing_indent = model_text[model_text.rfind("\n", 0, closing) + 1 : closing]
    body = model_text[:closing].rstrip()
    return f'{body},\n{child_indent}"{key}": {rendered}\n{closing_indent}}}'


def _set_status(model_text: str, status: str) -> str:
    return re.sub(r'("status"\s*:\s*)"[^"]*"', rf'\g<1>"{status}"', model_text, count=1)


def _set_submodels(model_text: str, submodels: list[str]) -> str:
    match = re.search(r'\n(\s*)"submodels"\s*:\s*', model_text)
    if match is None:
        raise SystemExit("modelo sem submodels")
    value_start = match.end()
    _, value_end = json.JSONDecoder().raw_decode(model_text, value_start)
    rendered = _render(submodels, match.group(1))
    return model_text[:value_start] + rendered + model_text[value_end:]


def _set_display_name(model_text: str, display_name: str) -> str:
    return re.sub(
        r'("displayName"\s*:\s*)"(?:[^"\\]|\\.)*"',
        lambda m: m.group(1) + json.dumps(display_name, ensure_ascii=False),
        model_text,
        count=1,
    )


def set_lifecycle(
    path: str,
    provider: str,
    submodels: list[str],
    lifecycle: dict | None,
    today: dt.date,
    display_name: str | None = None,
) -> str:
    """Grava `lifecycle` (None remove) nos `submodels` de `provider` e devolve o resumo.

    Se o grupo que contém os submodelos tiver outros, os pedidos saem para um grupo novo
    logo depois, cópia do original. Desligado (`is_shut_down`) também vira inactive.
    """
    if lifecycle is not None:
        errors = lifecycle_errors(lifecycle)
        if errors:
            raise SystemExit("lifecycle inválido: " + "; ".join(errors))
    text = Path(path).read_text(encoding="utf-8")
    wanted = set(submodels)
    spans = [s for s in model_spans(text) if s.provider == provider and wanted & set(s.data["submodels"])]
    if not spans:
        raise SystemExit(f"{path}: nenhum modelo de {provider} com {', '.join(submodels)}")
    found = {sub for span in spans for sub in span.data["submodels"]} & wanted
    if found != wanted:
        raise SystemExit(f"{path}: não encontrados em {provider}: {', '.join(sorted(wanted - found))}")
    summary = []
    for span in sorted(spans, key=lambda s: s.start, reverse=True):
        original = text[span.start : span.end]
        mine = [s for s in span.data["submodels"] if s in wanted]
        others = [s for s in span.data["submodels"] if s not in wanted]
        target = original
        if others:
            target = _set_submodels(original, mine)
            target = _set_display_name(
                target, display_name or f"{span.data.get('displayName', mine[0])} ({', '.join(mine)})"
            )
        if lifecycle is None:
            target = re.sub(r',\n\s*"lifecycle"\s*:\s*\{[^{}]*\}', "", target, count=1)
        else:
            target = _with_key(target, "lifecycle", lifecycle)
            if is_shut_down(lifecycle, today):
                target = _set_status(target, "inactive")
        if others:
            kept = _set_submodels(original, others)
            indent = _indent_of(text, span.start)
            replacement = f"{kept},\n{indent}{target}"
            summary.append(f"{provider}: {', '.join(mine)} separados de {', '.join(others)}")
        else:
            replacement = target
            summary.append(f"{provider}: {', '.join(mine)} atualizados")
        text = text[: span.start] + replacement + text[span.end :]
    json.loads(text)  # o arquivo tem que continuar válido
    Path(path).write_text(text, encoding="utf-8")
    return "\n".join(reversed(summary))


# --- Descoberta de modelos novos -------------------------------------------------------


def _catalog_name(key: str, prefixes: set[str]) -> str | None:
    """Nome que o catálogo usaria para a chave da LiteLLM; None para variante regional.

    `gemini/gemini-4-neon` vira `gemini-4-neon`; `accounts/fireworks/models/x`, `x`.
    Chaves como `bedrock/us-gov-west-1/x` têm preço de uma região e ficam de fora.
    """
    head, _, rest = key.partition("/")
    name = rest if rest and head in prefixes else key
    if name.startswith("accounts/fireworks/models/"):
        return name.rsplit("/", 1)[-1]
    return None if "/" in name else name


_UNSTABLE = re.compile(r"(preview|experimental|-exp\b|-exp-|latest)", re.IGNORECASE)


def discover(
    files: list[str], litellm: dict, only: set[str], include_unstable: bool = False
) -> list[dict]:
    """Modelos de chat da LiteLLM, com preço e sem data de desligamento, fora do catálogo.

    É uma lista de candidatos, não uma decisão: o catálogo só tem o que a AUMO oferece,
    e quem cadastra confere na fonte do provedor se o modelo está disponível.
    """
    known: dict[str, set[str]] = {}
    for path in files:
        for provider in load_json(path)["providers"]:
            names = known.setdefault(provider["base_model_name"], set())
            for model in provider["models"]:
                names.update(s.lower() for s in model["submodels"])
    candidates = []
    for base, litellm_providers in LITELLM_PROVIDERS.items():
        if only and base not in only:
            continue
        for key, entry in litellm.items():
            if not isinstance(entry, dict) or entry.get("litellm_provider") not in litellm_providers:
                continue
            if entry.get("mode") != "chat" or entry.get("input_cost_per_token") is None:
                continue
            if entry.get("deprecation_date"):
                continue
            name = _catalog_name(key, {base, *litellm_providers})
            if name is None:
                continue
            if name.lower() in known.get(base, set()):
                continue
            if not include_unstable and _UNSTABLE.search(name):
                continue
            if any(c["provider"] == base and c["submodel"] == name for c in candidates):
                continue
            candidates.append(
                {
                    "provider": base,
                    "submodel": name,
                    "litellm_key": key,
                    "input_cost_per_token": entry.get("input_cost_per_token"),
                    "output_cost_per_token": entry.get("output_cost_per_token"),
                    "max_input_tokens": entry.get("max_input_tokens"),
                    "max_output_tokens": entry.get("max_output_tokens"),
                    "supports_function_calling": bool(entry.get("supports_function_calling")),
                    "supports_vision": bool(entry.get("supports_vision")),
                }
            )
    return sorted(candidates, key=lambda c: (c["provider"], c["submodel"]))


# --- Cadastro de modelo novo ---------------------------------------------------------


_COST_KEYS = (
    "input_cost_per_token",
    "output_cost_per_token",
    "cache_read_input_token_cost",
    "cache_creation_input_token_cost",
)


def model_from_litellm(display_name: str, submodels: list[str], entry: dict) -> dict:
    """Grupo novo no formato do catálogo, com limites, preços e capacidades da LiteLLM."""
    if entry.get("input_cost_per_token") is None or entry.get("output_cost_per_token") is None:
        raise SystemExit("a LiteLLM não tem preço de entrada e saída para este modelo")
    max_input = entry.get("max_input_tokens") or entry.get("max_tokens")
    max_output = entry.get("max_output_tokens") or entry.get("max_tokens")
    if not max_input or not max_output:
        raise SystemExit("a LiteLLM não informa max_input_tokens/max_output_tokens")
    model: dict = {
        "displayName": display_name,
        "submodels": submodels,
        "max_input_tokens": int(max_input),
        "max_output_tokens": int(max_output),
    }
    for key in _COST_KEYS:
        if entry.get(key) is not None:
            model[key] = float(entry[key])
    model["supports_function_calling"] = bool(entry.get("supports_function_calling"))
    model["supports_vision"] = bool(entry.get("supports_vision"))
    model["status"] = "active"
    return model


def add_model(path: str, provider: str, model: dict, provider_name: str | None = None) -> str:
    """Acrescenta `model` no fim dos modelos de `provider`, preservando a formatação.

    Dois provedores podem ter o mesmo `base_model_name` (OpenAI e AUMO Neuron são `openai`):
    nesse caso `provider_name` (o `name` do provedor no arquivo) escolhe qual.
    """
    text = Path(path).read_text(encoding="utf-8")
    data = json.loads(text)
    targets = [
        (index, p)
        for index, p in enumerate(data["providers"])
        if p["base_model_name"] == provider and provider_name in {None, p.get("name")}
    ]
    if not targets:
        raise SystemExit(f"{path}: provedor {provider} ({provider_name or 'qualquer nome'}) não existe")
    if len(targets) > 1:
        names = ", ".join(str(p.get("name")) for _, p in targets)
        raise SystemExit(f"{path}: {provider} aparece em mais de um provedor ({names}): use --provider-name")
    target_index, target = targets[0]
    existing = {s for m in target["models"] for s in m["submodels"]}
    repeated = sorted(set(model["submodels"]) & existing)
    if repeated:
        raise SystemExit(f"{path}: {provider} já tem {', '.join(repeated)}")
    spans = [span for span in model_spans(text) if span.provider_index == target_index]
    if not spans:
        raise SystemExit(f"{path}: {provider} não tem modelos para servir de referência")
    last = max(spans, key=lambda span: span.end)
    indent = _indent_of(text, last.start)
    rendered = _render(model, indent)
    text = text[: last.end] + f",\n{indent}{rendered}" + text[last.end :]
    json.loads(text)
    Path(path).write_text(text, encoding="utf-8")
    return f"{provider}: {', '.join(model['submodels'])} cadastrados"


# --- CLI -----------------------------------------------------------------------------


def _today(value: str | None) -> dt.date:
    return dt.date.fromisoformat(value) if value else dt.datetime.now(dt.UTC).date()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="valida lifecycle e compara com a LiteLLM")
    check.add_argument("files", nargs="*")
    check.add_argument("--today", help="data de referência (AAAA-MM-DD, padrão: hoje em UTC)")
    check.add_argument("--warn-days", type=int, default=30)
    check.add_argument("--litellm-file", help="cost map local em vez de baixar do GitHub")
    check.add_argument("--no-litellm", action="store_true", help="não compara com a LiteLLM")
    check.add_argument("--json", action="store_true")

    setter = sub.add_parser("set", help="grava lifecycle de submodelos de um provedor")
    setter.add_argument("--file", required=True)
    setter.add_argument("--provider", required=True, help="base_model_name")
    setter.add_argument("--submodel", action="append", required=True)
    setter.add_argument("--state", choices=STATES)
    setter.add_argument("--shutdown-date")
    setter.add_argument("--announced-at")
    setter.add_argument("--replacement")
    setter.add_argument("--redirects-to")
    setter.add_argument("--source-url")
    setter.add_argument("--checked-at", help="padrão: hoje em UTC")
    setter.add_argument("--note")
    setter.add_argument("--display-name", help="nome do grupo novo, quando separa submodelos")
    setter.add_argument("--remove", action="store_true", help="tira o lifecycle")
    setter.add_argument("--today")

    disc = sub.add_parser("discover", help="modelos da LiteLLM fora do catálogo")
    disc.add_argument("files", nargs="*")
    disc.add_argument("--provider", action="append", default=[], help="base_model_name")
    disc.add_argument("--litellm-file")
    disc.add_argument("--include-unstable", action="store_true", help="inclui preview/exp/latest")

    adder = sub.add_parser("add", help="cadastra modelo novo com dados da LiteLLM")
    adder.add_argument("--file", required=True)
    adder.add_argument("--provider", required=True, help="base_model_name")
    adder.add_argument("--provider-name", help="name do provedor, quando o base_model_name se repete")
    adder.add_argument("--submodel", action="append", required=True)
    adder.add_argument("--display-name", required=True)
    adder.add_argument("--litellm-key", help="chave no cost map (padrão: achada pelo submodelo)")
    adder.add_argument("--litellm-file")

    args = parser.parse_args(argv)
    base_dir = Path(__file__).parent
    default_files = [str(base_dir / name) for name in DEFAULT_FILES]

    if args.command == "set":
        today = _today(args.today)
        lifecycle = None
        if not args.remove:
            lifecycle = {
                key: value
                for key, value in (
                    ("state", args.state),
                    ("shutdown_date", args.shutdown_date),
                    ("announced_at", args.announced_at),
                    ("replacement", args.replacement),
                    ("redirects_to", args.redirects_to),
                    ("source_url", args.source_url),
                    ("checked_at", args.checked_at or today.isoformat()),
                    ("note", args.note),
                )
                if value
            }
        print(set_lifecycle(args.file, args.provider, args.submodel, lifecycle, today, args.display_name))
        return 0

    files = getattr(args, "files", None) or default_files
    litellm = None
    if args.command in {"discover", "add"} or not args.no_litellm:
        try:
            litellm = load_json(args.litellm_file or LITELLM_PRICING_URL)
        except OSError as exc:
            print(f"erro ao carregar o cost map da LiteLLM: {exc}", file=sys.stderr)
            return 2

    if args.command == "add":
        if args.provider not in LITELLM_PROVIDERS:
            print(f"provedor sem mapeamento na LiteLLM: {args.provider}", file=sys.stderr)
            return 2
        if args.litellm_key:
            entry = (litellm or {}).get(args.litellm_key)
        else:
            hit = resolve(build_index(litellm or {}), LITELLM_PROVIDERS[args.provider], args.submodel[0])
            entry = hit[1] if hit else None
        if not isinstance(entry, dict):
            print("modelo não encontrado na LiteLLM; use --litellm-key", file=sys.stderr)
            return 2
        model = model_from_litellm(args.display_name, args.submodel, entry)
        print(add_model(args.file, args.provider, model, args.provider_name))
        return 0

    if args.command == "discover":
        candidates = discover(files, litellm or {}, set(args.provider), args.include_unstable)
        for candidate in candidates:
            print(json.dumps(candidate, ensure_ascii=False))
        print(f"{len(candidates)} candidatos", file=sys.stderr)
        return 0

    today = _today(args.today)
    index = build_index(litellm) if litellm else None
    findings = [f for path in files for f in check_file(path, today, index, args.warn_days)]
    if args.json:
        print(json.dumps([f.__dict__ for f in findings], indent=2, ensure_ascii=False))
    else:
        for level, label in (("error", "ERRO"), ("warning", "AVISO"), ("info", "CONFERIR")):
            rows = [f for f in findings if f.level == level]
            if rows:
                print(f"\n{label} ({len(rows)})")
                for f in rows:
                    print(f"  {f.file}  {f.provider}/{', '.join(f.submodels)}: {f.message}")
        errors = sum(f.level == "error" for f in findings)
        print(f"\n{errors} erros, {len(findings) - errors} avisos/conferências")
    return 1 if any(f.level == "error" for f in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
