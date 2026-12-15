"""Modal image and in-container Minecraft server shared by the cloud launchers."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import modal

from chronoharness.harness.llm_client import PROVIDER_KEY_ENV, UnifiedLLMClient, env_without_api_keys
from chronoharness.mc import MinecraftRcon, RconConfig
from chronoharness.mc.rcon_client import RconError

PROJECT_DIR = Path(__file__).resolve().parents[1]
# Official vanilla 1.21.4 server.jar from the Mojang version manifest
SERVER_JAR_URL = "https://piston-data.mojang.com/v1/objects/4707d00eb834b446575d89a61a11b5d548d8c001/server.jar"

SERVER_PROPERTIES = """level-type=minecraft\\:flat
generator-settings={{"layers":[{{"block":"minecraft:bedrock","height":1}},{{"block":"minecraft:smooth_stone","height":3}}],"biome":"minecraft:plains"}}
gamemode={gamemode}
difficulty={difficulty}
online-mode=false
spawn-protection=0
allow-flight=true
enable-command-block=true
enable-rcon=true
rcon.password=chronoharness
rcon.port=25575
max-tick-time=-1
pause-when-empty-seconds=0
view-distance=10
simulation-distance=10
generate-structures=false
spawn-animals=false
spawn-monsters=false
spawn-npcs=false
"""

_server_image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("openjdk-21-jre-headless", "curl")
    .run_commands(f"mkdir -p /mc && curl -fsSL {SERVER_JAR_URL} -o /mc/server.jar")
    .pip_install("openai>=1.50.0", "anthropic>=0.40.0", "google-genai>=1.0.0", "pydantic>=2.7.0", "numpy>=2.0.0")
)


def _with_source(base: modal.Image) -> modal.Image:
    # Both packages land in /root, which is on the container's import path
    return base.add_local_python_source(
        "chronoharness",
        "embodied",
        ignore=lambda path: path.suffix not in (".py", ".mjs") or "node_modules" in path.parts,
    )


# Track 1 only needs Java and Python
rcon_image = _with_source(_server_image)

# Node resolves the Mineflayer install in /root/node_modules from /root/embodied/*.mjs
bot_image = _with_source(
    _server_image.apt_install("ca-certificates", "gnupg").run_commands(
        "curl -fsSL https://deb.nodesource.com/setup_22.x | bash -",
        "apt-get install -y nodejs",
        "cd /root && npm install mineflayer@4.39.0 mineflayer-pathfinder@2.4.5 vec3@0.1.8",
    )
)


def forwarded_api_keys(*models: str) -> dict[str, str]:
    """Keys the given models need, passed to a worker as a call argument so they are never stored in the image."""
    names = {name for model in models for name in PROVIDER_KEY_ENV[UnifiedLLMClient.detect_provider(model)]}
    return {name: os.environ[name] for name in sorted(names) if os.environ.get(name)}


@contextmanager
def minecraft_server(gamemode: str, difficulty: str, *, grass_world: bool = False) -> Iterator[MinecraftRcon]:
    """Boot a fresh world inside the worker and yield its RCON connection."""
    run_dir = Path("/tmp/mc_run")
    # Always start from a clean world directory so warm Modal containers never leak prior match terrain/state
    shutil.rmtree(run_dir, ignore_errors=True)
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "eula.txt").write_text("eula=true\n")
    props = SERVER_PROPERTIES.format(gamemode=gamemode, difficulty=difficulty)
    if grass_world:
        props = props.replace('{"block":"minecraft:smooth_stone","height":3}',
                              '{"block":"minecraft:stone","height":58},{"block":"minecraft:dirt","height":4},{"block":"minecraft:grass_block","height":1}')
    (run_dir / "server.properties").write_text(props)
    server = subprocess.Popen(
        ["java", "-Xms1G", "-Xmx2G", "-jar", "/mc/server.jar", "nogui"],
        cwd=run_dir,
        env=env_without_api_keys(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    rcon = MinecraftRcon(RconConfig(host="127.0.0.1", port=25575, password="chronoharness"))
    try:
        deadline = time.monotonic() + 90
        while True:
            try:
                rcon.connect()
                break
            except (OSError, RconError):
                if time.monotonic() > deadline:
                    raise RuntimeError("Minecraft 1.21.4 server failed to boot in the Modal container") from None
                time.sleep(1.0)
        yield rcon
    finally:
        rcon.close()
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
