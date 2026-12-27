#!/usr/bin/env python3
"""Focused, non-deploying local checks for the optional tproxy module."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TPROXY = ROOT / "tproxy"
FAILURES = []
PASSES = []


def check(condition, message):
    if condition:
        PASSES.append(message)
    else:
        FAILURES.append(message)


def read(path):
    return (ROOT / path).read_text()


def run(cmd, *, input_text=None, env=None, cwd=ROOT):
    merged = os.environ.copy()
    if env:
        merged.update(env)
    return subprocess.run(
        cmd,
        input=input_text,
        text=True,
        capture_output=True,
        cwd=cwd,
        env=merged,
    )


def validate_public_ipv4(value):
    parts = value.split(".")
    if len(parts) != 4:
        return False
    for part in parts:
        if not part.isdigit() or part.startswith("0") or len(part) > 3 or int(part) > 255:
            return False
    a, b, c = map(int, parts[:3])
    if a in (0, 10, 127) or a >= 224:
        return False
    if a == 100 and 64 <= b <= 127:
        return False
    if a == 169 and b == 254:
        return False
    if a == 172 and 16 <= b <= 31:
        return False
    if a == 192 and b == 168:
        return False
    if a == 192 and b == 0 and c in (0, 2):
        return False
    if a == 192 and b == 88 and c == 99:
        return False
    if a == 198 and b in (18, 19):
        return False
    if a == 198 and b == 51 and c == 100:
        return False
    if a == 203 and b == 0 and c == 113:
        return False
    return True


def validate_base_path(value):
    return bool(
        value
        and len(value) <= 128
        and not value.startswith("/")
        and not value.endswith("/")
        and all(
            re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", segment)
            for segment in value.split("/")
        )
    )


def validate_secret(value):
    if not re.fullmatch(r"([0-9a-f]{32}|dd[0-9a-f]{32})", value):
        return False
    raw = value[2:] if value.startswith("dd") else value
    return len(raw) == 32 and len(set(raw)) > 1 and raw != "0123456789abcdef0123456789abcdef"


def check_static_assets():
    expected = [
        "tproxy/build/Dockerfile.tproxy-server",
        "tproxy/build/Dockerfile.mtproxy",
        "tproxy/build/mtproxy-entrypoint.sh",
        "tproxy/build/lib.sh",
        "tproxy/docker-compose.tproxy.yml",
        "tproxy/Caddyfile.tproxy.example",
        "tproxy/README.md",
        "ansible/templates/tproxy_config.json.j2",
        "ansible/templates/tproxy_profiles.json.j2",
        "ansible/templates/tproxy_env.j2",
        "ansible/templates/mtproxy_secret.j2",
        "ansible/templates/tproxy_caddy.j2",
    ]
    for path in expected:
        check((ROOT / path).is_file(), f"exists: {path}")

    relay_dockerfile = read("tproxy/build/Dockerfile.tproxy-server")
    check(
        "c8adb8b7c6b7fc46c12ae3acb68be9070c26a8e8" in relay_dockerfile,
        "tproxy-server Dockerfile pins upstream commit",
    )
    check(
        'test "$(git rev-parse HEAD)" = "${TPROXY_SERVER_COMMIT}"' in relay_dockerfile,
        "tproxy-server build verifies checked-out commit",
    )
    check("go test ./..." in relay_dockerfile and "go build" in relay_dockerfile,
          "tproxy-server build runs tests and builds relay")
    overlay = read("tproxy/docker-compose.tproxy.yml")
    check("image: urbaevmax/tproxy-server:latest" in overlay
          and "image: urbaevmax/mtproxy:latest" in overlay,
          "compose overlay uses published tproxy images")

    mt_dockerfile = read("tproxy/build/Dockerfile.mtproxy")
    check(
        "f36d8af769ffaeac36978d38c2c0f6d1104c2137" in mt_dockerfile
        and "919795c416b870670841a21d1930ad97a24c7b84b9eb8c6f9e3de32f2fdf4655" in mt_dockerfile,
        "MTProxy Dockerfile pins commit and archive checksum",
    )
    check("sha256sum -c -" in mt_dockerfile and "make -j" in mt_dockerfile,
          "MTProxy Dockerfile verifies archive and builds from source")
    check("telegrammessenger/proxy" not in (mt_dockerfile + relay_dockerfile).lower(),
          "no unverified upstream proxy image is referenced")

    build_files = sorted(p.name for p in (TPROXY / "build").iterdir() if p.is_file())
    check(
        build_files == ["Dockerfile.mtproxy", "Dockerfile.tproxy-server", "lib.sh", "mtproxy-entrypoint.sh"],
        "isolated build context has only build assets (no runtime secrets)",
    )
    for secret_name in ("token.key", "profiles.json", "config.json", "mtproxy_secret"):
        check(secret_name not in build_files, f"build context excludes {secret_name}")


def check_caddy():
    caddyfile = read("Caddyfile")
    required = [
        "order forward_proxy before file_server",
        "forward_proxy {",
        "basic_auth {$PROXY_USER} {$PROXY_PASS}",
        "probe_resistance {$PROBE_DOMAIN}",
        "@connect method CONNECT",
        "respond @connect 405",
        "import /etc/caddy/tproxy/*.caddy",
        "root * /srv/site",
        "file_server",
        "handle_errors 404",
        "rewrite * /404.html",
    ]
    for item in required:
        check(item in caddyfile, f"Caddyfile preserves: {item}")
    check(not re.search(r"(?m)^\s*log\b", caddyfile), "Caddyfile adds no access logging")
    check(not re.search(r"(?m)^\s*(reverse_proxy|handle|handle_path)\b", caddyfile),
          "base Caddyfile has no unconditional tproxy route")
    import_pos = caddyfile.index("import /etc/caddy/tproxy/*.caddy")
    route_pos = caddyfile.index("route {")
    root_pos = caddyfile.index("root * /srv/site")
    check(route_pos < import_pos < root_pos, "tproxy snippet import sits inside existing route after CONNECT guard")

    snippet = read("tproxy/Caddyfile.tproxy.example")
    check("@tproxy {" in snippet, "snippet uses a named matcher block")
    check("host {$DOMAIN}" in snippet, "snippet restricts route to requested hostname")
    check("path /BASE_PATH/*" in snippet, "snippet matches only the trailing-slash prefix")
    check("reverse_proxy @tproxy 127.0.0.1:8080" in snippet, "snippet forwards prefix to loopback relay")
    check("response_header_timeout 40s" in snippet, "snippet sets relay response header timeout")
    for bad in ("handle_path", "strip_prefix", "uri strip_prefix", "rewrite", "log "):
        check(bad not in snippet, f"snippet does not strip/rewrite/log ({bad})")

    template = read("ansible/templates/tproxy_caddy.j2")
    check("host {$DOMAIN}" in template, "Ansible snippet template restricts route to requested hostname")
    check("path /{{ tproxy_base_path | string }}/*" in template, "Ansible snippet template uses dedicated base path")
    check("reverse_proxy @tproxy 127.0.0.1:8080" in template, "Ansible snippet template forwards to relay loopback")

    # Approximate Caddy path matcher behavior for the generated snippet.
    prefix = "slug-1"
    pattern = re.compile(rf"^/{re.escape(prefix)}/")
    check(pattern.search("/slug-1/") is not None, "prefix route matches /P/")
    check(pattern.search("/slug-1/api/v1/session") is not None, "prefix route matches /P/api/v1/session")
    check(pattern.search("/slug-1") is None, "bare /P stays normal site")
    check(pattern.search("/api/v1/session") is None, "root API path stays normal site")
    check(pattern.search("/other/slug-1/") is None, "prefix does not match elsewhere")


def validate_config_schema(cfg):
    check(cfg.get("public_hostname") == "proxy.example.net", "config hostname rendered")
    check(validate_base_path(cfg.get("base_path", "")), "config base_path schema valid")
    check(cfg.get("listen") == "127.0.0.1:8080", "relay listens on loopback")
    check(cfg.get("admin_listen") == "127.0.0.1:8081", "relay admin listens on loopback")
    check(cfg.get("listen") != cfg.get("admin_listen"), "relay public/admin listeners differ")
    check(cfg.get("public_dir") == "/srv/site", "relay public_dir uses same site mount")
    check((ROOT / "site" / "index.html").is_file(), "site/index.html exists for public_dir")
    check(cfg.get("static_routes") == "exact", "relay static_routes uses upstream exact mode")
    check(cfg.get("token_key_file") == "/etc/tproxy-server/token.key", "config token key path")
    check(cfg.get("profiles_file") == "/etc/tproxy-server/profiles.json", "config profiles path")
    check(cfg.get("enable_pprof") is False, "relay pprof disabled")


def check_templates():
    config_template = read("ansible/templates/tproxy_config.json.j2")
    rendered = (
        config_template.replace("{{ proxy_domain | string }}", "proxy.example.net")
        .replace("{{ tproxy_base_path | string }}", "slug-1")
    )
    try:
        cfg = json.loads(rendered)
        validate_config_schema(cfg)
    except Exception as exc:
        check(False, f"config template renders valid JSON/schema: {exc}")

    profiles_template = read("ansible/templates/tproxy_profiles.json.j2")
    check("{{ tproxy_secret | string }}" in profiles_template, "profiles template coerces secret to string")
    sample_secret = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
    rendered_profiles = profiles_template.replace("{{ tproxy_secret | string }}", sample_secret)
    try:
        profiles = json.loads(rendered_profiles)
        check(isinstance(profiles.get("profiles"), list) and len(profiles["profiles"]) == 1,
              "profiles template has one profile")
        profile = profiles["profiles"][0]
        check(profile.get("name") == "default", "profile name default")
        check(validate_secret(profile.get("secret", "")), "profile secret schema valid")
        check(profile.get("backend") == "127.0.0.1:2398", "profile backend is loopback MTProxy")
        check(profile.get("carrier_mode") == "https", "profile carrier_mode valid")
        check(set(profile) == {"name", "secret", "backend", "carrier_mode"}, "profile has only allowed fields")
    except Exception as exc:
        check(False, f"profiles template renders valid JSON/schema: {exc}")

    mt_secret = read("ansible/templates/mtproxy_secret.j2")
    check("set secret_value = tproxy_secret | string" in mt_secret,
          "MTProxy secret template coerces bare numeric secret to string")
    check("secret_value[:2] == 'dd'" in mt_secret and "secret_value[2:]" in mt_secret,
          "MTProxy secret template strips dd client-padding prefix")
    check(mt_secret.rstrip().endswith("-%}"),
          "MTProxy secret template trims whitespace/newline to preserve literal bytes")
    check("replic" not in mt_secret.lower() and "printf" not in mt_secret,
          "MTProxy secret template contains no generated secrets")

    token = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="
    import base64
    decoded = base64.b64decode(token, validate=True)
    check(len(decoded) == 32, "sample token key base64 decodes to 32 bytes")
    check(validate_secret("dd0f1e2d3c4b5a69788796a5b4c3d2e10f"), "secret validator accepts dd-prefixed secret")
    check(validate_public_ipv4("8.8.8.8"), "public IPv4 validator accepts public address")
    check(validate_public_ipv4("127.0.0.1") is False, "public IPv4 validator rejects loopback")


def service_block(text, name):
    # Extract a top-level compose service block by indentation for static checks.
    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if re.fullmatch(rf"  {re.escape(name)}:", line):
            start = index
            break
    if start is None:
        return ""
    block = [lines[start]]
    for line in lines[start + 1:]:
        if line.startswith("  ") and not line.startswith("    ") and line.strip() and not line.strip().startswith("#"):
            break
        block.append(line)
    return "\n".join(block)


def check_compose_static():
    base = read("docker-compose.yml")
    override = read("tproxy/docker-compose.tproxy.yml")
    check("tproxy-server" not in base and "mtproxy" not in base, "default compose has no tproxy services")
    check("ports:" not in override, "tproxy overlay publishes no new ports")
    check("network_mode: \"service:caddy\"" in override, "tproxy services share caddy namespace")
    relay = service_block(override, "tproxy-server")
    mtproxy = service_block(override, "mtproxy")
    check("network_mode:" in relay and "network_mode:" in mtproxy, "both tproxy services set network_mode")
    check("ports:" not in relay and "ports:" not in mtproxy, "tproxy services have no ports")
    check("depends_on:" not in service_block(override, "caddy"), "caddy does not depend on relay")
    check("caddy:" in relay and "mtproxy:" in relay, "relay depends on caddy and mtproxy start order")
    check("caddy:" in mtproxy, "mtproxy depends on caddy namespace")
    check("image: urbaevmax/tproxy-server:latest" in relay
          and "image: urbaevmax/mtproxy:latest" in mtproxy,
          "compose overlay uses published tproxy images")
    check("build:" not in relay and "build:" not in mtproxy,
          "compose overlay does not build tproxy images")
    check("env_file:" not in relay, "tproxy-server has no env_file")
    check("./tproxy/runtime/mtproxy.env" in mtproxy, "mtproxy uses private sidecar env file")
    check("TPROXY_PUBLIC_IP" not in read("docker-compose.yml"), "base compose unaffected by tproxy env")
    env_template = read("ansible/templates/tproxy_env.j2")
    check("TPROXY_PUBLIC_IP={{ tproxy_public_ip }}" in env_template
          and not any(k in env_template for k in ("SECRET", "TOKEN", "PASS", "KEY")),
          "sidecar env template contains only non-secret public IP")
    check("tproxy_public_ip" not in read("ansible/templates/caddy_env.j2"),
          "sidecar public IP changes do not alter Caddy env/restart Caddy")
    for forbidden in ("tproxy_token_key", "PROXY_PASS", "MT_PROXY_SECRET", "TPROXY_SECRET"):
        check(forbidden not in override, f"compose overlay has no secret env variable {forbidden}")
    for mount in ("./tproxy/runtime/profiles.json", "./tproxy/runtime/token.key",
                  "./tproxy/runtime/config.json", "./tproxy/runtime/mtproxy_secret",
                  "./tproxy/runtime/mtproxy.env", "./tproxy/runtime/routes"):
        check(mount in override, f"private runtime bind/prep prepared: {mount}")
    check("./tproxy.caddy:/etc/caddy/tproxy/tproxy.caddy:ro" in service_block(override, "caddy"),
          "overlay mounts opt-in snippet only into caddy")
    check(read(".gitignore").find("tproxy/runtime/") != -1, "gitignore excludes local tproxy runtime")
    check(read(".dockerignore").find("tproxy/runtime/") != -1, "dockerignore excludes tproxy runtime")


def check_playbook():
    playbook = read("ansible/playbook.yml")
    example = read("ansible/host_vars/example.yml.example")
    check("tproxy_enabled: false" in example, "example host_vars defaults tproxy off")
    check('tproxy_enabled_effective: "{{ tproxy_enabled | default(false) | bool }}"' in playbook,
          "playbook defaults tproxy_enabled to false")
    check("when: not tproxy_enabled_effective | bool" in playbook, "cleanup/disabled path is gated")
    check("when: tproxy_enabled_effective | bool" in playbook, "enabled block is gated")
    check("import /etc/caddy/tproxy/*.caddy" in read("Caddyfile"), "default Caddyfile has only empty-safe import")

    for token in ("tproxy_base_path", "tproxy_secret", "tproxy_token_key_b64", "tproxy_public_ip",
                  "validate_public_ipv4"):
        check(token in playbook, f"playbook validates/uses {token}")
    check("fileglob" not in playbook, "playbook collision check does not use file-only fileglob")
    check("ansible.builtin.find" in playbook and "file_type: any" in playbook and "recurse: false" in playbook,
          "controller find includes directory entries for collision checks")
    check("tproxy_site_entries.files" in playbook and "map('lower')" in playbook,
          "collision check is case-insensitive against local site entries")
    secret_validation = playbook[playbook.index("name: Validate tproxy secret and token key"):playbook.index("name: Validate tproxy public IPv4")]
    check("no_log: true" in secret_validation, "secret validation task uses no_log")
    check("(tproxy_secret | default('') | string)" in secret_validation,
          "secret validation coerces bare numeric secret to string")
    check("no_log: true" in playbook and "diff: false" in playbook,
          "secret rendering uses no_log and diff false")
    check(playbook.count("no_log: true") >= 5, "all tproxy secret-bearing tasks suppress logs")
    check("base64 -d" not in playbook, "playbook does not use blocked base64 -d shell")
    check("python3 -c" in playbook and "base64.b64decode" in playbook and "len(data) != 32" in playbook,
          "token key decoded binary-safely with Python stdlib from stdin")
    check("changed_when: \"(tproxy_token_result.stdout | default('') | trim) == 'changed'\"" in playbook,
          "token key changed_when is exact, not substring of unchanged")
    check("openssl rand" not in playbook and "/dev/urandom" not in playbook,
          "playbook generates no secrets")
    check("chown 10001:10001" in playbook and "chmod 0400" in playbook,
          "token key owner/mode enforced")

    cleanup = playbook[playbook.index("name: Check for managed tproxy artifacts"):playbook.index("name: Manage optional tproxy service")]
    check("tproxy_managed_marker" in cleanup and "tproxy_managed_here" in cleanup,
          "disabled cleanup is guarded by managed marker/overlay presence")
    check("Remove managed tproxy sidecar containers by compose labels" in cleanup
          and "label=com.docker.compose.project=caddy-proxy" in cleanup and "sort -u" in cleanup,
          "sidecar cleanup targets compose project labels only with deduplicated IDs")
    check("for name in" not in cleanup and "docker container inspect" not in cleanup,
          "sidecar cleanup does not also remove fixed container names")
    check("caddy-proxy-tproxy-server" not in playbook and "caddy-proxy-mtproxy" not in playbook,
          "playbook does not address fixed sidecar names")
    check("name: Mark tproxy as managed on this host" in playbook,
          "enabled path writes managed marker")
    check("name: Remove managed opt-in tproxy artifacts" in cleanup and "state: absent" in cleanup,
          "disabled path removes only managed tproxy artifacts")

    pull_pos = playbook.index("name: Pull Caddy and tproxy images for opt-in tproxy overlay")
    start_pos = playbook.index("name: Start Caddy with opt-in tproxy route")
    sidecar_start_pos = playbook.index("name: Start opt-in tproxy services")
    before_pos = playbook.index("name: Record current Caddy container id before reconciliation")
    after_pos = playbook.index("name: Record current Caddy container id after reconciliation")
    check("name: Build pinned tproxy images" not in playbook
          and "build, tproxy-server" not in playbook,
          "playbook does not build tproxy images")
    check("tproxy_build_dir" not in playbook and "Copy tproxy build assets" not in playbook,
          "playbook does not copy build assets to hosts")
    check("tproxy_build_src_dir" in playbook,
          "controller build source retained for lib.sh validation")
    check(pull_pos < start_pos < sidecar_start_pos,
          "published tproxy images pulled before starting Caddy and sidecars")
    check(before_pos < pull_pos and start_pos < after_pos,
          "Caddy container id is sampled before pull and after reconciliation")
    check("name: Detect whether Caddy was recreated" in playbook and "tproxy_caddy_recreated" in playbook,
          "sidecar force-recreate includes Caddy recreation/netns refresh")
    check("tproxy_caddy_recreated | default(false) | bool" in playbook,
          "Caddy recreation flag is evaluated as boolean")
    setfact = playbook[playbook.index("name: Record tproxy change flags"):playbook.index("name: Start Caddy\n")]
    caddy_part = setfact[:setfact.index("tproxy_service_changed")]
    check("tproxy_override_result" not in caddy_part and "tproxy_caddy_result" in caddy_part,
          "sidecar-only changes do not force-recreate Caddy")
    check("'--pull', 'never'" in playbook
          and "pull, caddy, tproxy-server, mtproxy]" in playbook,
          "enabled path pulls caddy and tproxy images and uses --pull never for local images")
    start_base = playbook[playbook.index("name: Start Caddy\n"):pull_pos]
    check("'--pull', 'always'" in start_base, "default Start Caddy keeps --pull always")
    check("docker-compose.tproxy.yml" in playbook, "playbook uses opt-in overlay")
    check("--force-recreate" in playbook and "tproxy_service_changed" in playbook and "tproxy_caddy_changed" in playbook,
          "recreate decisions are tracked on config changes")
    check("name: Wait for tproxy readiness and health" in playbook, "single combined readiness/health wait task")
    sidecar_start = playbook[playbook.index("name: Start opt-in tproxy services"):playbook.index("name: Wait for tproxy readiness and health")]
    check("'up', '-d', '--pull', 'never', '--no-deps'" in sidecar_start
          and "'tproxy-server', 'mtproxy'" in sidecar_start,
          "sidecar up uses --no-deps so --force-recreate cannot recreate Caddy")
    for old in ("Wait for tproxy relay health", "Wait for tproxy relay readiness", "Wait for MTProxy health endpoint"):
        check(old not in playbook, f"repetitive readiness task removed: {old}")
    check("http://127.0.0.1:8081/healthz" in playbook and "http://127.0.0.1:8081/readyz" in playbook
          and "http://127.0.0.1:8888/stats" in playbook,
          "playbook checks relay health, readiness, and MTProxy health")
    check("turn_enabled | default(false) | bool" in playbook and "turn_dir: /opt/turn" in playbook,
          "TURN tasks are preserved")
    check("tproxy" not in playbook[playbook.index("name: Manage UFW firewall"):playbook.index("name: Ensure the Caddy project directory exists")],
          "tproxy adds no UFW rules/ports")
    check("tproxy_enabled: false" in example and "tproxy_base_path" in example and "tproxy_token_key_b64" in example,
          "example host_vars documents tproxy Vault variables")


def check_shell_helpers():
    for script in ("tproxy/build/lib.sh", "tproxy/build/mtproxy-entrypoint.sh"):
        result = run(["sh", "-n", script])
        check(result.returncode == 0, f"shell syntax valid: {script}")

    script = ". tproxy/build/lib.sh; "
    cases = [
        ("validate_public_ipv4 8.8.8.8", True),
        ("validate_public_ipv4 10.1.2.3", False),
        ("validate_public_ipv4 127.0.0.1", False),
        ("validate_public_ipv4 203.0.113.10", False),
        ("validate_public_ipv4 999.1.1.1", False),
        ("validate_base_path slug-1", True),
        ("validate_base_path team/slug_2", True),
        ("validate_base_path /slug", False),
        ("validate_base_path slug/", False),
        ("validate_base_path slug//two", False),
        ("validate_base_path slug.dot", False),
        ("validate_mtproxy_secret 0f1e2d3c4b5a69788796a5b4c3d2e10f", True),
        ("validate_mtproxy_secret 00000000000000000000000000000000", False),
        ("validate_mtproxy_secret abc", False),
        ("validate_mtproxy_secret 0123456789ABCDEF0123456789abcdef", False),
    ]
    for command, expected in cases:
        result = run(["sh", "-c", script + command])
        ok = (result.returncode == 0) == expected
        check(ok, f"lib.sh case {'pass' if expected else 'reject'}: {command}")

    entrypoint = read("tproxy/build/mtproxy-entrypoint.sh")
    for item in ("--nat-info", "getProxySecret", "getProxyConfig", "proxy-multi.conf", "proxy-secret",
                 "MTPROXY_REFRESH_INTERVAL", "-S \"$MT_PROXY_SECRET\""):
        check(item in entrypoint, f"entrypoint implements: {item}")
    check(entrypoint.count("--connect-timeout 10 --max-time 60") == 2,
          "both routing data curls have bounded connect/total timeouts")
    check("mtproto-proxy -u mtproxy -p 8888 -H 2398 -S \"$MT_PROXY_SECRET\"" in entrypoint
          and "-M \"$WORKERS\" -C \"$MAX_CONNECTIONS\" --http-stats" in entrypoint
          and "--aes-pwd \"$ROUTE_DIR/proxy-secret\"" in entrypoint,
          "MTProxy launch uses verified upstream flags including --http-stats")
    check("MT_PROXY_SECRET=" in entrypoint and "printenv" not in entrypoint,
          "secret read from private file, not environment")
    check("getProxySecret" in entrypoint and "secret_valid" in entrypoint,
          "routing secret validated/cached")
    check("refresh_changed" in entrypoint and "mtproxy_config_changed" in entrypoint,
          "routing refresh restarts only on change")


def check_optional_commands():
    # Ansible syntax check (no host execution).
    if shutil.which("ansible-playbook"):
        result = run(["ansible-playbook", "-i", "ansible/inventory.example.ini", "ansible/playbook.yml", "--syntax-check"])
        check(result.returncode == 0, f"ansible-playbook --syntax-check: {result.stderr.strip()[-200:]}")
    else:
        print("SKIP ansible-playbook --syntax-check (not installed)")

    if not shutil.which("docker"):
        print("SKIP docker compose config checks (docker not installed)")
        return

    temp_root = Path.home() / ".opencode" / "tmp"
    temp_root.mkdir(parents=True, exist_ok=True)
    fixture = Path(tempfile.mkdtemp(prefix="tproxy-compose-", dir=temp_root))
    try:
        shutil.copy(ROOT / "docker-compose.yml", fixture / "docker-compose.yml")
        (fixture / "tproxy" / "runtime" / "routes").mkdir(parents=True)
        for name in ("config.json", "profiles.json", "token.key", "mtproxy_secret", "mtproxy.env"):
            (fixture / "tproxy" / "runtime" / name).write_text(
                "TPROXY_PUBLIC_IP=8.8.8.8\n" if name == "mtproxy.env" else "{}"
            )
        (fixture / "tproxy.caddy").write_text("")
        shutil.copy(TPROXY / "docker-compose.tproxy.yml", fixture / "docker-compose.tproxy.yml")
        (fixture / ".env").write_text(
            "DOMAIN=proxy.example.net\n"
            "EMAIL=ops@proxy.example.net\n"
            "PROXY_USER=dummy-test-user\n"
            "PROXY_PASS=dummy-test-value\n"
            "PROBE_DOMAIN=abc123.localhost\n"
            "TPROXY_PUBLIC_IP=8.8.8.8\n"
        )
        # The overlay is deployed/copied into the compose project root.
        base_result = run(
            ["docker", "compose", "-f", "docker-compose.yml", "config", "--format", "json"],
            cwd=fixture,
        )
        if base_result.returncode != 0:
            check(False, f"docker compose default config parses: {base_result.stderr.strip()[-300:]}")
        else:
            base_cfg = json.loads(base_result.stdout)
            services = base_cfg.get("services", {})
            check(set(services) == {"caddy"}, "docker compose default config has only caddy")
            caddy_ports = services["caddy"].get("ports", [])
            published = sorted(p.get("published") for p in caddy_ports)
            check(published == ["443", "80"], "default compose publishes only 80 and 443")
        override_result = run(
            ["docker", "compose", "-f", "docker-compose.yml", "-f", "docker-compose.tproxy.yml", "config", "--format", "json"],
            cwd=fixture,
            env={"TPROXY_PUBLIC_IP": "8.8.8.8"},
        )
        if override_result.returncode != 0:
            check(False, f"docker compose overlay config parses: {override_result.stderr.strip()[-300:]}")
        else:
            cfg = json.loads(override_result.stdout)
            services = cfg.get("services", {})
            check(set(services) == {"caddy", "tproxy-server", "mtproxy"},
                  "overlay adds exactly tproxy-server and mtproxy")
            for name in ("tproxy-server", "mtproxy"):
                svc = services[name]
                check(svc.get("network_mode") == "service:caddy", f"compose config {name} shares caddy network")
                check(not svc.get("ports"), f"compose config {name} publishes no ports")
                env = svc.get("environment") or {}
                check(not any(k in env for k in ("TPROXY_SECRET", "MT_PROXY_SECRET", "PROXY_PASS")),
                      f"compose config {name} has no secret env")
                check(svc.get("read_only") is True and svc.get("cap_drop") == ["ALL"],
                      f"compose config {name} is hardened")
            caddy = services["caddy"]
            check(set(caddy.get("depends_on") or {}) == set(), "compose config caddy has no relay dependency")
            check(sorted(p.get("published") for p in caddy.get("ports", [])) == ["443", "80"],
                  "compose overlay keeps only caddy 80/443 published")
            relay = services["tproxy-server"]
            check("caddy" in (relay.get("depends_on") or {}), "compose config relay depends on caddy start")
            check(relay.get("image") == "urbaevmax/tproxy-server:latest"
                  and "build" not in relay,
                  "compose config relay uses published image without build")
            check(services["mtproxy"].get("image") == "urbaevmax/mtproxy:latest"
                  and "build" not in services["mtproxy"],
                  "compose config mtproxy uses published image without build")
            mounts = " ".join(v.get("source", "") for v in relay.get("volumes", []))
            check("runtime" in mounts and "site" in mounts, "compose config mounts runtime and site read-only")
            caddy_volumes = " ".join(v.get("source", "") for v in caddy.get("volumes", []))
            check("tproxy.caddy" in caddy_volumes, "compose config mounts snippet only for enabled overlay")
        # Manual usage passes the overlay from its repository path.
        shutil.copy(TPROXY / "docker-compose.tproxy.yml", fixture / "tproxy" / "docker-compose.tproxy.yml")
        manual_result = run(
            ["docker", "compose", "-f", "docker-compose.yml", "-f", "tproxy/docker-compose.tproxy.yml", "config", "--format", "json"],
            cwd=fixture,
            env={"TPROXY_PUBLIC_IP": "8.8.8.8"},
        )
        check(manual_result.returncode == 0, "compose overlay config works from repository path")
    except Exception as exc:
        check(False, f"docker compose overlay checks run: {exc}")
    finally:
        shutil.rmtree(fixture, ignore_errors=True)


def check_ansible_validate():
    if not shutil.which("ansible-playbook"):
        print("SKIP ansible --tags validate (not installed)")
        return
    temp_root = Path.home() / ".opencode" / "tmp"
    temp_root.mkdir(parents=True, exist_ok=True)
    fixture = Path(tempfile.mkdtemp(prefix="tproxy-ansible-", dir=temp_root))
    try:
        inventory = fixture / "inventory.ini"
        inventory.write_text(
            "[proxy]\n"
            f"localhost ansible_connection=local ansible_python_interpreter={sys.executable}\n"
        )
        base_vars = {
            "proxy_domain": "proxy-check-7c3a2.net",
            "proxy_user": "proxy-check-user",
            "proxy_password": "Q7mK2vP9xL4nR8tW",
            "probe_domain": "a7c3e91b2d4f.localhost",
            "acme_email": "ops-7c3a2@proxy-check-7c3a2.net",
        }
        tproxy_vars = {
            "tproxy_enabled": True,
            "tproxy_base_path": "ops-check-7c3a",
            "tproxy_secret": "a1b2c3d4e5f60718293a4b5c6d7e8f90",
            "tproxy_token_key_b64": "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=",
            "tproxy_public_ip": "8.8.8.8",
        }
        env = {
            "ANSIBLE_GATHERING": "explicit",
            "ANSIBLE_RETRY_FILES_ENABLED": "false",
            "ANSIBLE_LOCAL_TEMP": str(fixture / "ansible-local-tmp"),
        }

        def validate_case(label, variables, expect_ok, expect_text=None):
            vars_file = fixture / f"{label}.json"
            vars_file.write_text(json.dumps(variables))
            result = run(
                [
                    "ansible-playbook",
                    "-i",
                    str(inventory),
                    "ansible/playbook.yml",
                    "--tags",
                    "validate",
                    "-e",
                    f"@{vars_file}",
                ],
                env=env,
            )
            combined = result.stdout + result.stderr
            if expect_ok:
                check(result.returncode == 0, f"ansible --tags validate {label} passes: {combined.strip()[-300:]}")
            else:
                check(result.returncode != 0, f"ansible --tags validate {label} fails as expected")
            if expect_text:
                check(expect_text in combined, f"ansible --tags validate {label} reports {expect_text}")

        validate_case("off", base_vars, True)
        validate_case("on", {**base_vars, **tproxy_vars}, True, "Validate tproxy public IPv4")
        numeric_secret_vars = {**base_vars, **tproxy_vars, "tproxy_secret": 12345678901234567890123456789012}
        validate_case("numeric-secret", numeric_secret_vars, True)
        for bad_path in ("css", "CSS", "posts"):
            collision_vars = {**base_vars, **tproxy_vars, "tproxy_base_path": bad_path}
            validate_case(f"collision-{bad_path}", collision_vars, False, "tproxy_base_path")
    except Exception as exc:
        check(False, f"ansible --tags validate checks run: {exc}")
    finally:
        shutil.rmtree(fixture, ignore_errors=True)


def main():
    check_static_assets()
    check_caddy()
    check_templates()
    check_compose_static()
    check_playbook()
    check_shell_helpers()
    check_optional_commands()
    check_ansible_validate()
    for message in PASSES:
        print(f"PASS {message}")
    for message in FAILURES:
        print(f"FAIL {message}")
    print(f"\n{len(PASSES)} passed, {len(FAILURES)} failed")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
