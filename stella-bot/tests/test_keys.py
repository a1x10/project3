"""Ключи Groq / OpenRouter / Gemini / OpenAI из панели: несколько ключей по очереди, лимит — следующий ключ."""

import json

import httpx
import pytest

from bot.keys import STORE, KeyStore, mask
from bot.llm import LLMError, SwitchingLLM
from bot.llm.base import ToolSpec
from bot.llm.openai_compat import OpenAICompatLLM, check_key

from .conftest import make_settings
from .test_admin import auth, login, panel, fast_login  # noqa: F401 — фикстуры панели

KEY_A = "gsk_" + "a" * 40
KEY_B = "gsk_" + "b" * 40


def chat_reply(text=None, tool=None):
    msg = {"role": "assistant", "content": text}
    if tool:
        msg["tool_calls"] = [{"id": "c1", "type": "function",
                              "function": {"name": tool[0], "arguments": json.dumps(tool[1])}}]
    return {"choices": [{"message": msg}]}


async def test_keys_rotate_on_rate_limit_and_tools_work():
    store = KeyStore()
    a = await store.add("openrouter", KEY_A, "первый")
    await store.add("openrouter", KEY_B)
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        key = req.headers["authorization"].split()[1]
        body = json.loads(req.content)
        seen.append((key, body))
        if key == KEY_A:
            return httpx.Response(429, json={"error": {"message": "rate limit"}}, headers={"retry-after": "30"})
        if body["messages"][-1]["role"] == "tool":
            return httpx.Response(200, json=chat_reply("на улице +5"))
        return httpx.Response(200, json=chat_reply(tool=("weather", {"city": "Алматы"})))

    called = []

    async def weather(args):
        called.append(args)
        return "+5"

    llm = OpenAICompatLLM("openrouter", "claude-opus-5-5", store, transport=httpx.MockTransport(handler))
    reply = await llm.ask(system="ты Стелла", prompt="какая погода?",
                          tools=[ToolSpec("weather", "погода", {"type": "object", "properties": {}}, weather)])
    assert reply.text == "на улице +5" and called == [{"city": "Алматы"}]
    assert seen[0][1]["model"] == "google/gemini-3.5-flash-lite"  # модель Anthropic подменена моделью провайдера
    assert a.id in store.cooldown and "лимит" in a.last_error
    # следующий запрос: ключ A на паузе — сразу B
    seen.clear()
    await llm.ask(system="s", prompt="ещё")
    assert seen[0][0] == KEY_B


async def test_all_keys_fail_and_no_keys():
    store = KeyStore()
    llm = OpenAICompatLLM("openrouter", "", store, transport=httpx.MockTransport(lambda r: httpx.Response(401)))
    with pytest.raises(LLMError, match="нет ключей"):
        await llm.ask(system="s", prompt="p")
    await store.add("openrouter", KEY_A)
    with pytest.raises(LLMError, match="все ключи"):
        await llm.ask(system="s", prompt="p")
    assert "не принят" in store.keys[0].last_error


async def test_key_validation_and_mask():
    store = KeyStore()
    with pytest.raises(ValueError):
        await store.add("openrouter", "short")
    with pytest.raises(ValueError):
        await store.add("nope", KEY_A)
    await store.add("openrouter", KEY_A)
    with pytest.raises(ValueError, match="уже"):
        await store.add("openrouter", KEY_A)
    assert mask(KEY_A) == "gsk_…aaaa" and KEY_A not in json.dumps(store.public())


async def test_test_key_lists_models():
    ok, detail, models = await check_key("openrouter", KEY_A, transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"data": [{"id": "llama-3.3-70b-versatile"}, {"id": "~deepseek/deepseek-flash-latest"}]})))
    assert ok and models == ["llama-3.3-70b-versatile", "~deepseek/deepseek-flash-latest"] and "2" in detail
    ok, detail, _ = await check_key("openrouter", KEY_A, transport=httpx.MockTransport(
        lambda r: httpx.Response(401, json={"error": {"message": "Invalid API Key"}})))
    assert not ok and "Invalid API Key" in detail


def test_backend_for_providers(tmp_path):
    s = make_settings(tmp_path, llm_backend="openrouter", alt_model="llama-3.3-70b-versatile")
    assert s.backend_for(s.local_today()) == ("openrouter", "llama-3.3-70b-versatile")
    assert s.anthropic_off() and not s.model_off()
    s.llm_backend = "agent_sdk"
    assert not s.anthropic_off()
    llm = SwitchingLLM(make_settings(tmp_path, llm_backend="openrouter"))
    backend, kind, _ = llm._backend()
    assert kind == "openrouter" and backend.default_model == "google/gemini-3.5-flash-lite"


async def test_panel_keys_flow(panel, brain, monkeypatch):  # noqa: F811
    async def fake_test(provider, key, transport=None):
        return True, "ключ работает, моделей: 1", ["llama-3.3-70b-versatile"]

    monkeypatch.setattr("bot.llm.openai_compat.check_key", fake_test)
    h = auth((await login(panel)).json()["token"])
    r = await panel.put("/admin/api/keys/active", json={"backend": "openrouter"}, headers=h)
    assert r.status_code == 400  # сначала ключ
    r = await panel.post("/admin/api/keys", json={"provider": "openrouter", "key": KEY_A, "label": "мой"}, headers=h)
    data = r.json()
    assert r.status_code == 200 and data["test"]["ok"] and data["key"]["masked"] == "gsk_…aaaa"
    assert KEY_A not in r.text
    listing = (await panel.get("/admin/api/keys", headers=h)).json()
    assert KEY_A not in json.dumps(listing) and len(listing["keys"]) == 1
    groq = next(p for p in listing["providers"] if p["id"] == "openrouter")
    assert "llama-3.3-70b-versatile" in groq["models"]
    kid = data["key"]["id"]
    assert (await panel.patch(f"/admin/api/keys/{kid}", json={"disabled": True}, headers=h)).json()["key"]["disabled"]
    await panel.patch(f"/admin/api/keys/{kid}", json={"disabled": False}, headers=h)
    r = await panel.put("/admin/api/keys/active", json={"backend": "openrouter", "model": "deepseek/deepseek-v4-flash"},
                        headers=h)
    assert r.json()["active"]["backend"] == "openrouter" and brain.s.llm_backend == "openrouter"
    assert brain.s.llm_backend_after == "openrouter"  # и после окончания бонусных кредитов — тоже Groq
    assert brain.s.alt_model == "deepseek/deepseek-v4-flash"
    # ключи переживают перезапуск
    STORE.keys = []
    await STORE.load()
    assert STORE.keys and STORE.keys[0].key == KEY_A
    assert (await panel.delete(f"/admin/api/keys/{kid}", headers=h)).json()["ok"]
    assert (await panel.delete(f"/admin/api/keys/{kid}", headers=h)).status_code == 404
    assert (await panel.get("/admin/api/keys")).status_code == 401


async def test_env_key_alias_and_old_backends(tmp_path):
    from bot.keys import ENV_KEYS

    ENV_KEYS["openrouter"] = "sk-or-v1-" + "x" * 40
    try:
        store = KeyStore()
        seen = []

        def handler(req):
            seen.append((json.loads(req.content)["model"], req.headers["authorization"]))
            return httpx.Response(200, json=chat_reply("привет"))

        llm = OpenAICompatLLM("openrouter", "deepseek/deepseek-flash-latest", store,
                              transport=httpx.MockTransport(handler))
        assert (await llm.ask(system="s", prompt="p")).text == "привет"
        assert seen[0] == ("~deepseek/deepseek-flash-latest", "Bearer sk-or-v1-" + "x" * 40)
        assert store.has("openrouter") and "x" * 40 not in json.dumps(store.public())
        assert OpenAICompatLLM("openrouter", "auto", store).default_model == "google/gemini-3.5-flash-lite"
    finally:
        ENV_KEYS["openrouter"] = ""
    s = make_settings(tmp_path, llm_backend="custom", alt_model="")  # убранные провайдеры — теперь OpenRouter
    assert s.backend_for(s.local_today()) == ("openrouter", "")


def test_deploy_provider_routing(tmp_path):
    # DeepSeek V4.1 через deploy.com: свой бэкенд; чужая модель туда не уходит, и обратно — тоже
    s = make_settings(tmp_path, llm_backend="deploy", alt_model="google/gemini-3.5-flash-lite")
    assert s.backend_for(s.local_today()) == ("deploy", "deepseek-ai/deepseek-v4.1-flash-1214")
    s = make_settings(tmp_path, llm_backend="openrouter", alt_model="deepseek-ai/deepseek-v4.1-flash-1214")
    assert s.backend_for(s.local_today()) == ("openrouter", "")


async def test_deploy_requests_go_to_deploy_with_its_key():
    store = KeyStore()
    await store.add("deploy", "k" * 24)
    await store.add("openrouter", KEY_A)
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((str(req.url), req.headers["authorization"], json.loads(req.content)["model"]))
        return httpx.Response(200, json=chat_reply("привет"))

    llm = OpenAICompatLLM("deploy", "deepseek-ai/deepseek-v4.1-flash-1214", store,
                          transport=httpx.MockTransport(handler))
    assert (await llm.ask(system="s", prompt="п")).text == "привет"
    assert seen == [("https://api-sf1-cdn.deploy.com/api/v1/chat/completions", "Bearer " + "k" * 24,
                     "deepseek-ai/deepseek-v4.1-flash-1214")]


async def test_deploy_key_is_really_checked():
    # список моделей deploy.com отдаёт и без ключа — неверный ключ должен отсеять короткий запрос
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "deepseek-ai/deepseek-v4.1-flash-1214"}]})
        if req.headers["authorization"] != "Bearer " + "k" * 24:
            return httpx.Response(401, json={"status_code": 401, "message": "Token is invalid or expired"})
        return httpx.Response(200, json=chat_reply("h"))

    ok, _, models = await check_key("deploy", "k" * 24, transport=httpx.MockTransport(handler))
    assert ok and models == ["deepseek-ai/deepseek-v4.1-flash-1214"]
    ok, detail, _ = await check_key("deploy", "x" * 24, transport=httpx.MockTransport(handler))
    assert not ok and "Token is invalid" in detail


async def test_deploy_down_falls_back_without_repeating_tools():
    store = KeyStore()
    await store.add("deploy", "k" * 24)
    await store.add("openrouter", KEY_A)
    models, called = [], []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        models.append(body["model"])
        if "deploy.com" in req.url.host:
            if body["messages"][-1]["role"] == "tool":
                return httpx.Response(503)
            return httpx.Response(200, json=chat_reply(tool=("bet", {})))
        return httpx.Response(200, json=chat_reply("ставка принята"))

    async def bet(args):
        called.append(args)
        return "ок"

    llm = OpenAICompatLLM("deploy", "", store, transport=httpx.MockTransport(handler))
    reply = await llm.ask(system="s", prompt="ставлю", tools=[ToolSpec("bet", "ставка", {"type": "object"}, bet)])
    assert reply.text == "ставка принята" and len(called) == 1
    assert models[-1] == "google/gemini-3.5-flash-lite" and reply.model.startswith("openrouter:")
    await store.remove(store.keys[1].id)  # запасного ключа нет — честная ошибка
    with pytest.raises(LLMError):
        await llm.ask(system="s", prompt="ещё", tools=[ToolSpec("bet", "ставка", {"type": "object"}, bet)])


async def test_panel_adds_and_activates_deploy(panel, brain, monkeypatch):  # noqa: F811
    async def fake_test(provider, key, transport=None):
        return True, "ключ работает", []

    monkeypatch.setattr("bot.llm.openai_compat.check_key", fake_test)
    h = auth((await login(panel)).json()["token"])
    r = await panel.post("/admin/api/keys", headers=h, json={"provider": "deploy", "key": "k" * 24})
    assert r.status_code == 200, r.text
    r = await panel.put("/admin/api/keys/active", headers=h, json={"backend": "deploy", "model": ""})
    assert r.status_code == 200, r.text
    assert r.json()["active"]["model"] == "deepseek-ai/deepseek-v4.1-flash-1214"
