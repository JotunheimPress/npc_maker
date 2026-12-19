"""npc_maker and ComfyUI (N3_PLAN.md S-3), against tests/fake_comfy_server.py: no GPU.

    .venv/bin/python -m pytest -q tests/test_comfy.py
"""
from __future__ import annotations

import asyncio
import copy
import importlib
import socket
import sys
from pathlib import Path

import httpx
import pytest

from services import gpu, kobold
from services import portrait_templates as pt
from services.comfy import ComfyCancelled, ComfyClient, ComfyError, ComfyUnreachable, NotInstalled, graphs
from tests import fake_comfy_server as fake

IGUANA = Path(__file__).resolve().parents[2] / "iguana_studio" / "comfyui-auto"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def comfy():
    fake.STATE.reset()
    return ComfyClient("http://comfy.test", poll_s=0.01, transport=httpx.ASGITransport(app=fake.app))


def _node(graph, class_type):
    found = [n["inputs"] for n in graph.values() if n["class_type"] == class_type]
    assert len(found) == 1, class_type
    return found[0]


@pytest.mark.parametrize("family", pt.FAMILIES)
def test_each_family_puts_the_profile_where_it_belongs(family):
    profile = {**pt.PROFILES[family], "width": 832, "height": 1216}
    g = graphs.build(profile, "a lighthouse keeper", "blurry", seed=1234, batch=3)
    latent = next(n["inputs"] for n in g.values() if "batch_size" in n["inputs"])
    assert (latent["width"], latent["height"], latent["batch_size"]) == (832, 1216, 3)
    if family == "sdxl":
        assert _node(g, "CheckpointLoaderSimple")["ckpt_name"] == profile["checkpoint"]
        k = _node(g, "KSampler")
        assert (k["seed"], k["steps"], k["sampler_name"], k["scheduler"], k["cfg"]) == (1234, 30, "dpmpp_2m", "karras", 6.0)
        texts = [n["inputs"]["text_g"] for n in g.values() if n["class_type"] == "CLIPTextEncodeSDXL"]
        assert texts == ["a lighthouse keeper", "blurry"]
    else:
        assert _node(g, "UNETLoader")["unet_name"] == profile["checkpoint"]
    if family == "zimage":
        k = _node(g, "KSampler")
        assert (k["seed"], k["steps"], k["sampler_name"], k["cfg"]) == (1234, 8, "res_multistep", 1.0)
        assert _node(g, "CLIPLoader")["type"] == "lumina2"
    if family == "flux2":
        assert _node(g, "RandomNoise")["noise_seed"] == 1234
        assert _node(g, "Flux2Scheduler") == {"steps": 4, "width": 832, "height": 1216}
        assert _node(g, "KSamplerSelect")["sampler_name"] == "euler"
        assert _node(g, "CFGGuider")["cfg"] == 1.0
        assert "ConditioningZeroOut" in {n["class_type"] for n in g.values()}       # Klein distilled


def test_bad_batch_or_seed_is_refused():
    for kw in ({"batch": 0}, {"batch": 5}, {"seed": -1}, {"seed": 2 ** 32}):
        with pytest.raises(graphs.GraphError):
            graphs.build(pt.PROFILES["sdxl"], "x", "", **{"seed": 1, "batch": 1, **kw})


@pytest.mark.skipif(not IGUANA.is_dir(), reason="Iguana Studio isn't checked out beside npc_maker")
@pytest.mark.parametrize("family", pt.FAMILIES)
def test_the_same_graph_as_iguana_studio(family, monkeypatch):
    monkeypatch.syspath_prepend(str(IGUANA))
    for name in [m for m in sys.modules if m == "workflows" or m.startswith("workflows.")]:
        monkeypatch.delitem(sys.modules, name)
    p = pt.PROFILES[family]
    args = dict(prompt="a lighthouse keeper", negative_prompt=p["negative"], checkpoint=p["checkpoint"],
                width=p["width"], height=p["height"], steps=p["steps"], cfg=p["cfg"], seed=99,
                filename_prefix=graphs.PREFIX)
    if family == "sdxl":
        theirs = importlib.import_module("workflows.text2img").build(sampler=p["sampler"], scheduler=p["scheduler"], **args)
    elif family == "zimage":
        theirs = importlib.import_module("workflows.zimage").build(**args)
    else:
        theirs = importlib.import_module("workflows.flux2").build(text_encoder="qwen_3_4b.safetensors",
                                                                  vae="flux2-vae.safetensors", **args)
    ours = graphs.build(p, "a lighthouse keeper", p["negative"], seed=99, batch=1,
                        installed={"text_encoders": ["qwen_3_4b.safetensors"], "vae": ["flux2-vae.safetensors"]})
    assert ours == theirs


def test_a_drawing_comes_back_as_pictures(comfy):
    fake.STATE.polls = 3
    seen = []
    p = pt.PROFILES["zimage"]
    installed = run(comfy.check(graphs.needs(p)))
    pid = run(comfy.queue(graphs.build(p, "x", "", seed=5, batch=2, installed=installed)))
    pictures = run(comfy.wait(pid, seen.append))
    assert len(pictures) == 2 and pictures[0] != pictures[1]
    assert all(b.startswith(b"\x89PNG") for b in pictures)
    assert seen == ["drawing"]
    run(comfy.forget(pid))
    assert pid not in fake.STATE.jobs


def test_a_missing_file_fails_before_queueing(comfy):
    for profile in ({**pt.PROFILES["sdxl"], "checkpoint": "nowhere.safetensors"},
                    {**pt.PROFILES["flux2"], "checkpoint": "flux-2-klein-base-4b.safetensors"}):
        with pytest.raises(NotInstalled) as e:
            run(comfy.check(graphs.needs(profile)))
        assert str(e.value) == f"{profile['checkpoint']} isn't installed in ComfyUI"
    assert fake.STATE.graphs == []


def test_failures_say_what_happened(comfy):
    g = graphs.build(pt.PROFILES["sdxl"], "x", "", seed=1)
    fake.STATE.refuse = "Value not in list: ckpt_name"
    with pytest.raises(ComfyError, match="refused the drawing: Value not in list"):
        run(comfy.queue(g))
    fake.STATE.refuse, fake.STATE.fail = "", "CUDA out of memory"
    with pytest.raises(ComfyError, match="couldn't draw it: CUDA out of memory"):
        run(comfy.wait(run(comfy.queue(g))))


def test_a_stopped_drawing_is_cancelled(comfy):
    fake.STATE.hold = True

    async def go():
        pid = await comfy.queue(graphs.build(pt.PROFILES["sdxl"], "x", "", seed=1))
        waiting = asyncio.create_task(comfy.wait(pid))
        await asyncio.sleep(0.05)
        await comfy.interrupt(pid)
        return await waiting
    with pytest.raises(ComfyCancelled):
        run(go())


def test_a_slow_drawing_times_out(comfy):
    fake.STATE.hold = True
    pid = run(comfy.queue(graphs.build(pt.PROFILES["sdxl"], "x", "", seed=1)))
    with pytest.raises(TimeoutError):
        run(comfy.wait(pid, timeout_s=0.05))


def test_a_drawing_comfyui_forgot_is_lost(comfy):
    fake.STATE.hold = True
    pid = run(comfy.queue(graphs.build(pt.PROFILES["sdxl"], "x", "", seed=1)))
    fake.STATE.jobs[pid]["lost"] = True                  # ComfyUI restarted: no queue entry, no history
    with pytest.raises(ComfyError, match="lost the drawing"):
        run(comfy.wait(pid))


def test_a_drawing_never_started_says_so(comfy):
    fake.STATE.hold = True
    pid = run(comfy.queue(graphs.build(pt.PROFILES["sdxl"], "x", "", seed=1)))
    run(comfy.queue(graphs.build(pt.PROFILES["sdxl"], "y", "", seed=2)))
    fake.STATE.jobs = dict(reversed(list(fake.STATE.jobs.items())))    # another app's job draws first
    with pytest.raises(TimeoutError, match="didn't start it"):
        run(comfy.wait(pid, timeout_s=0.05))


def test_nothing_listening_is_unreachable():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    client = ComfyClient(f"http://127.0.0.1:{port}", timeout=2)
    with pytest.raises(ComfyUnreachable, match="ComfyUI can't be reached right now"):
        run(client.installed("checkpoints"))
    with pytest.raises(ComfyUnreachable):
        run(client.queue({}))


def test_one_gpu_turn_for_the_model_and_comfyui(comfy):
    """A KoboldCPP generation and a ComfyUI wait never overlap (D-6, R-28), whichever starts first."""
    fake.STATE.polls = 5
    log = []

    async def model_call(name):
        async with kobold.gpu():
            log.append(("start", name))
            await asyncio.sleep(0.03)
            log.append(("end", name))

    async def drawing(name):
        async with gpu.turn():
            log.append(("start", name))
            pid = await comfy.queue(graphs.build(pt.PROFILES["sdxl"], "x", "", seed=1))
            await comfy.wait(pid)
            async with kobold.gpu():                 # re-entrant: no deadlock inside one turn
                pass
            log.append(("end", name))

    async def go():
        await asyncio.gather(drawing("d1"), model_call("m1"), drawing("d2"), model_call("m2"))
    run(go())
    assert len(log) == 8
    for i in range(0, 8, 2):
        assert log[i][0] == "start" and log[i + 1] == ("end", log[i][1]), log


def test_the_profiles_and_graphs_do_not_share_state():
    p = copy.deepcopy(pt.PROFILES["sdxl"])
    graphs.build(p, "x", "", seed=1)
    assert p == pt.PROFILES["sdxl"]
