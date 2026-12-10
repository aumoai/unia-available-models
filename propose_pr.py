#!/usr/bin/env python3
"""Abre (ou atualiza) o PR do agente de catálogo com as mudanças dos models JSON.

Usado pelo agente de verificação diária da plataforma, no sandbox, depois de editar os
arquivos com `model_lifecycle.py`. Sempre o mesmo branch (`agente/catalogo-modelos`): uma
execução nova parte da `main`, refaz o branch e atualiza o PR aberto, em vez de abrir um
PR por dia. O branch é do agente; commit manual nele é sobrescrito.

Uso (token em GITHUB_TOKEN, nunca na linha de comando):
    python propose_pr.py --title "Catálogo: GPT-5 desligado" --body-file /tmp/corpo.md

Recusa enviar se `model_lifecycle.py check` acusar erro. Sem mudança nos arquivos, não faz
nada. Saída: 0 PR aberto/atualizado ou nada a fazer; 1 check com erro; 2 erro de uso/rede.
Só biblioteca padrão (roda no sandbox sem instalar nada).
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

CATALOG_FILES = ("models.json", "models_aws.json", "models_bees.json")
DEFAULT_BRANCH = "agente/catalogo-modelos"
AUTHOR = "Agente de catálogo AUMO <catalogo-modelos@aumo.ai>"
# GITHUB_API_URL só existe para os testes (servidor falso); o padrão é a API pública.
API = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")


def run(*args: str, extra_env: dict[str, str] | None = None) -> str:
    env = {**os.environ, **(extra_env or {})}
    result = subprocess.run(args, check=True, capture_output=True, text=True, env=env)
    return result.stdout.strip()


def repository() -> str:
    """`dono/repo` do remote origin (https ou ssh)."""
    # O endereço gravado, sem as trocas de `insteadOf` que o `remote get-url` aplica.
    url = run("git", "config", "--get", "remote.origin.url")
    match = re.search(r"github\.com[:/](?P<repo>[^/]+/[^/]+?)(?:\.git)?$", url)
    if match is None:
        raise SystemExit(f"remote origin não é do GitHub: {url}")
    return match.group("repo")


def changed_files() -> list[str]:
    """Models JSON alterados. `-z` mantém o formato `XY nome` sem depender de espaços."""
    status = subprocess.run(
        ["git", "status", "--porcelain", "-z", "--", *CATALOG_FILES],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return [entry[3:] for entry in status.split("\0") if len(entry) > 3]


def api(method: str, path: str, token: str, payload: dict | None = None) -> object:
    request = urllib.request.Request(
        API + path,
        method=method,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
            return json.load(response)
    except urllib.error.HTTPError as error:
        detail = error.read().decode(errors="replace")[:500]
        raise SystemExit(f"GitHub {method} {path}: {error.code} {detail}") from error


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--title", required=True)
    parser.add_argument("--body-file", required=True)
    parser.add_argument("--branch", default=DEFAULT_BRANCH)
    parser.add_argument("--base", default="main")
    args = parser.parse_args(argv)

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        print("GITHUB_TOKEN não definido", file=sys.stderr)
        return 2
    body = Path(args.body_file).read_text(encoding="utf-8")
    files = changed_files()
    if not files:
        print("nenhuma mudança nos models JSON: nada a propor")
        return 0
    check = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("model_lifecycle.py")), "check", "--no-litellm"],
        capture_output=True,
        text=True,
    )
    if check.returncode != 0:
        print(check.stdout + check.stderr)
        print("model_lifecycle.py check acusou erro: corrija antes de propor", file=sys.stderr)
        return 1

    repo = repository()
    name, email = AUTHOR.rsplit(" <", 1)
    identity = {
        "GIT_AUTHOR_NAME": name,
        "GIT_AUTHOR_EMAIL": email.rstrip(">"),
        "GIT_COMMITTER_NAME": name,
        "GIT_COMMITTER_EMAIL": email.rstrip(">"),
    }
    run("git", "checkout", "-B", args.branch)
    run("git", "add", "--", *files)
    run("git", "commit", "-m", args.title, extra_env=identity)
    # O token vai no cabeçalho da chamada, nunca na URL do remote nem no log.
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    run(
        "git",
        "-c",
        f"http.https://github.com/.extraheader=AUTHORIZATION: basic {basic}",
        "push",
        "--force",
        "origin",
        f"HEAD:refs/heads/{args.branch}",
    )

    owner = repo.split("/", 1)[0]
    open_prs = api("GET", f"/repos/{repo}/pulls?state=open&head={owner}:{args.branch}", token)
    if isinstance(open_prs, list) and open_prs:
        number = open_prs[0]["number"]
        pull = api("PATCH", f"/repos/{repo}/pulls/{number}", token, {"title": args.title, "body": body})
        print(f"PR atualizado: {pull['html_url']}")  # type: ignore[index]
    else:
        pull = api(
            "POST",
            f"/repos/{repo}/pulls",
            token,
            {"title": args.title, "body": body, "head": args.branch, "base": args.base},
        )
        print(f"PR aberto: {pull['html_url']}")  # type: ignore[index]
    return 0


if __name__ == "__main__":
    sys.exit(main())
