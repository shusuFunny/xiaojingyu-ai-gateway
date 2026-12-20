# 此文件在隔离的真实双后端、MySQL 和 Qdrant 上验证 RAG 合同。
# 可控的本机上游用来证明同维模型隔离、重建并发、部分删除失败与计费分支。
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys

import httpx
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from conftest import tag, wait_for


COL = "/api/kb/collections"
DOC = "/api/kb/documents/"
SEARCH = "/api/rag/search"
QUERY = "/api/rag/query"
ERR = "ERR-RAG-431"


def checked(response, status=200, code=None):
    assert response.status_code == status, (response.request.url, response.text)
    data = response.json()
    if code:
        assert data["error"]["code"] == code
    return data


def library(lab, *, name=None, user=None, visibility="PRIVATE", **config):
    return checked(lab.cp.post(COL, headers=user or lab.admin, json={
        "name": name or "RAG-" + tag(), "visibility": visibility, **config,
    }))


def make_user(lab):
    user, password = "rag-" + tag(), "Rag-Password-" + tag()
    account = checked(lab.cp.post("/api/admin/users", headers=lab.admin, json={
        "username": user, "password": password, "role": "USER",
    }))
    result = checked(lab.cp.post("/api/auth/login", json={"username": user, "password": password}))
    return account, {"Authorization": "Bearer " + result["access_token"]}


def upload(lab, collection, name, body, *, user=None):
    return lab.cp.post(f"{COL}/{collection}/documents", headers=user or lab.admin,
                       files={"file": (name, body, "application/octet-stream")}, timeout=15)


def find_doc(lab, collection, document, user=None):
    result = checked(lab.cp.get(f"{COL}/{collection}/documents", headers=user or lab.admin))
    return next((row for row in result if row["id"] == document), None)


def ready(lab, collection, document, version=1):
    def state():
        row = find_doc(lab, collection, document)
        assert row and row["status"] != "FAILED", row
        return row if row["status"] == "READY" and row["active_index_version"] == version else None
    return wait_for(state, timeout=15)


def search(lab, query, *ids, user=None, **kwargs):
    return lab.ai.post(SEARCH, headers=user or lab.admin, timeout=15,
                       json={"query": query, "collection_ids": ids, **kwargs})


def points(lab, document, profile=None, version=None):
    prefix = os.environ["GW_QDRANT_PREFIX"] + "rag_"
    with httpx.Client(base_url=os.environ["GW_QDRANT_URL"], trust_env=False) as q:
        names = [row["name"] for row in checked(q.get("/collections"))["result"]["collections"]
                 if row["name"].startswith(prefix)]
        if profile is not None:
            names = [name for name in names if name == prefix + sha256(profile.encode()).hexdigest()[:12]]
        filters = [{"key": "document_id", "match": {"value": document}}]
        if version is not None:
            filters.append({"key": "index_version", "match": {"value": version}})
        return sum(checked(q.post(f"/collections/{name}/points/count", json={
            "filter": {"must": filters}, "exact": True,
        }))["result"]["count"] for name in names)


def pdf(text=None):
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    if text:
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        stream = DecodedStreamObject()
        stream.set_data(("BT /F1 12 Tf 60 700 Td (" + text + ") Tj ET").encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def test_qdrant_readiness_is_required(lab):
    checked(lab.ai.get("/healthz"))
    checked(lab.mock.put("/rag-fixture/qdrant-unready", json={"unready": True}))
    try:
        checked(lab.ai.get("/healthz"), 503, "VECTOR_STORE_UNAVAILABLE")
    finally:
        checked(lab.mock.put("/rag-fixture/qdrant-unready", json={"unready": False}))
    checked(lab.ai.get("/healthz"))


def test_documents_and_validation(lab):
    collection = library(lab)["id"]
    md = f"# 运维\n## 访问控制\n### 故障\n{ERR} 只可按规程重试。".encode()
    doc = checked(upload(lab, collection, "../manual.md", md), 202)
    txt = checked(upload(lab, collection, "bom.txt", b"\xef\xbb\xbfbackup recovery"), 202)
    manual = checked(upload(lab, collection, "sample.pdf", pdf("Safety gate PDF")), 202)
    all_docs = [doc, txt, manual]
    for current in all_docs:
        current = ready(lab, collection, current["id"])
        rows = lab.sql("select * from kb_chunks where document_id=%s", current["id"])
        assert current["chunk_count"] == len(rows) == points(lab, current["id"])
    assert any(row["section_path"] == "运维 > 访问控制 > 故障"
               for row in lab.sql("select section_path from kb_chunks where document_id=%s", doc["id"]))
    assert lab.sql("select page_no,section_path from kb_chunks where document_id=%s", manual["id"]) == [
        {"page_no": 1, "section_path": "第 1 页"},
    ]
    archive = Path(os.environ["GW_KB_STORAGE_DIR"])
    relative = lab.sql("select storage_path from kb_documents where id=%s", doc["id"])[0]["storage_path"]
    path = archive / relative
    assert path.parent == archive / str(collection) and path.name != "manual.md" and path.is_file()
    checked(upload(lab, collection, "copy.txt", md), 409, "DOCUMENT_ALREADY_EXISTS")
    checked(upload(lab, collection, "invalid.doc", b"x"), 400, "UNSUPPORTED_FILE_TYPE")
    checked(upload(lab, collection, "empty.md", b""), 400, "EMPTY_FILE")
    checked(upload(lab, collection, "big.txt", b"x" * (10 * 1024 * 1024 + 1)), 413, "FILE_TOO_LARGE")
    empty_pdf = checked(upload(lab, collection, "scan.pdf", pdf()), 202)["id"]
    row = wait_for(lambda: row if (row := find_doc(lab, collection, empty_pdf))["status"] == "FAILED" else None)
    assert row["error_code"] == "EMPTY_OR_SCANNED_PDF"
    checked(lab.cp.delete(DOC + str(doc["id"]), headers=lab.admin))
    assert not path.exists() and points(lab, doc["id"]) == 0
    assert not lab.sql("select id from kb_chunks where document_id=%s", doc["id"])
    assert all(hit["document_id"] != doc["id"] for hit in checked(search(lab, ERR, collection))["hits"])
    checked(lab.cp.delete(f"{COL}/{collection}", headers=lab.admin))
    assert not list((archive / str(collection)).glob("*"))


def test_authority_and_internal_boundaries(lab):
    user, alice = make_user(lab)
    _, bob = make_user(lab)
    public = library(lab, visibility="PUBLIC")["id"]
    secret = library(lab, user=bob)["id"]
    doc = checked(upload(lab, secret, "secret.txt", b"Restricted SARA-32", user=bob), 202)["id"]
    ready(lab, secret, doc)
    checked(lab.cp.post(COL, headers=alice, json={"name": "bad", "visibility": "PUBLIC"}), 403, "FORBIDDEN")
    checked(lab.cp.patch(f"{COL}/{public}", headers=alice, json={"name": "wrong"}), 403, "FORBIDDEN")
    checked(lab.cp.delete(f"{COL}/{public}", headers=alice), 403, "FORBIDDEN")
    checked(upload(lab, public, "blocked.txt", b"test", user=alice), 403, "FORBIDDEN")
    checked(lab.cp.get(f"{COL}/{secret}/documents", headers=alice), 403, "FORBIDDEN")
    assert secret not in [row["id"] for row in checked(lab.cp.get(COL + "?scope=all", headers=alice))]
    assert checked(search(lab, "SARA-32", secret))["hits"]
    key, admin_key = lab.key()
    checked(search(lab, "SARA-32", secret, user=admin_key), 403, "FORBIDDEN")
    checked(search(lab, "SARA-32", public, secret, user=alice), 403, "FORBIDDEN")
    assert checked(search(lab, "SARA-32", secret, user=bob))["hits"]
    checked(lab.ai.post(QUERY, headers={**alice, "X-Api-Key-Id": str(key["id"])},
                        json={"query": "question", "model": "none", "stream": False}), 403, "NO_ACTIVE_API_KEY")
    checked(lab.cp.delete("/api/keys/" + str(key["id"]), headers=lab.admin))
    checked(search(lab, "SARA-32", public, user=admin_key), 401, "INVALID_API_KEY")
    alice_key = checked(lab.cp.post("/api/keys", headers=alice, json={"name": "test-access"}))
    alice_bearer = {"Authorization": "Bearer " + alice_key["key"]}
    checked(search(lab, "SARA-32", public, user=alice_bearer))
    lab.sql("update users set enabled=0 where id=%s", user["id"])
    for auth in (alice, alice_bearer):
        checked(search(lab, "SARA-32", public, user=auth), 401, "INVALID_SESSION")
    for auth in ({}, {"X-Internal-Token": "invalid"}):
        assert lab.cp.get(f"/internal/kb/documents/{doc}/content", headers=auth).status_code == 401
        assert lab.cp.post("/internal/kb/authorize", headers=auth, json={}).status_code == 401
        assert lab.ai.get("/internal/rag/embedding/active", headers=auth).status_code == 401
        assert lab.ai.post(f"/internal/rag/documents/{doc}/purge", headers=auth).status_code == 401
    web = "http://127.0.0.1:" + os.environ["WEB_PORT"]
    with httpx.Client(base_url=web, trust_env=False) as client:
        for url in ("/internal", f"/internal/kb/documents/{doc}/content", "/internal/rag/embedding/active"):
            assert client.get(url, headers={**lab.internal, "Accept": "text/html"}).status_code == 404


def channel(lab, model, capability, **options):
    row, _ = lab.channel(model, upstream_model=model, capability=capability, **options)
    return f"/api/admin/channels/{row['id']}"


def assert_ranks(lab, library_id, code_doc, text_doc):
    exact = checked(search(lab, ERR, library_id))["hits"]
    semantic = checked(search(lab, "recover password", library_id))["hits"]
    assert exact[0]["document_id"] == code_doc and exact[0]["bm25_rank"] == exact[0]["final_rank"] == 1
    assert semantic[0]["document_id"] == text_doc and semantic[0]["vector_rank"] == semantic[0]["final_rank"] == 1
    assert all(field in semantic[0] for field in ("bm25_score", "vector_score", "rrf_score", "rerank_score"))


def test_models_ranks_and_rebuild(lab):
    collection = library(lab)["id"]
    code = checked(upload(lab, collection, "code.txt", ERR.encode()), 202)["id"]
    syn = checked(upload(lab, collection, "reset.txt", b"reset password"), 202)["id"]
    for doc in (code, syn):
        assert ready(lab, collection, doc)["embedding_profile"] == "local:hash-256"
    assert_ranks(lab, collection, code, syn)
    suffix = tag()
    embed_a, embed_b = "embed-a-" + suffix, "embed-b-" + suffix
    first = channel(lab, embed_a, "embedding")
    rerank = channel(lab, "rerank-" + suffix, "rerank")
    second = failure = None
    try:
        for url, field in ((first, "embedding_dim"), (rerank, "result_count")):
            result = checked(lab.cp.post(url + "/probe", headers=lab.admin))
            assert result["ok"] and result[field] in (2, 32)
        checked(upload(lab, collection, "new.txt", b"new", user=lab.admin), 409, "EMBEDDING_MISMATCH")
        assert checked(search(lab, ERR, collection))["embedding_backends"] == ["local:hash-256"]

        other = library(lab)["id"]
        outside = checked(upload(lab, other, "separate.txt", b"public sample unrelated"), 202)["id"]
        profile_a = f"channel:{embed_a}@32"
        assert ready(lab, other, outside)["embedding_profile"] == profile_a
        mixed = checked(search(lab, ERR, collection, other))
        assert mixed["embedding_backends"] == sorted(["local:hash-256", profile_a])

        checked(lab.cp.post(f"{COL}/{collection}/reindex", headers=lab.admin), 202)
        for doc in (code, syn):
            assert ready(lab, collection, doc, 2)["embedding_profile"] == profile_a
            wait_for(lambda: points(lab, doc, "local:hash-256") == 0)
        assert_ranks(lab, collection, code, syn)
        assert checked(search(lab, ERR, collection))["rerank_backend"].startswith("channel:rerank-")

        failure = channel(lab, "fail-rerank-" + suffix, "rerank", weight=100)
        assert checked(search(lab, ERR, collection))["rerank_backend"] == "local:feature_fallback"

        second = channel(lab, embed_b, "embedding", weight=100)
        profile_b = f"channel:{embed_b}@32"
        checked(upload(lab, collection, "new.txt", b"new"), 409, "EMBEDDING_MISMATCH")
        checked(lab.cp.post(f"{COL}/{collection}/reindex", headers=lab.admin), 202)
        for doc in (code, syn):
            assert ready(lab, collection, doc, 3)["embedding_profile"] == profile_b
            wait_for(lambda: points(lab, doc, profile_a) == 0)
            assert points(lab, doc, profile_b) == 1
        assert_ranks(lab, collection, code, syn)
        assert checked(search(lab, ERR, collection, other))["embedding_backends"] == sorted([profile_a, profile_b])
        key, auth = lab.key()
        assert not {embed_a, embed_b}.intersection(
            row["id"] for row in checked(lab.ai.get("/v1/models", headers=auth))["data"]
        )
    finally:
        for url in (failure, second, rerank, first):
            if url:
                checked(lab.cp.delete(url, headers=lab.admin))


def test_live_version_and_idempotent_purge(lab):
    assert os.environ.get("GW_QA_QDRANT_PROXY") == "1", "Run QA with the scoped Qdrant proxy"
    prior = library(lab)["id"]
    old_doc = checked(upload(lab, prior, "fixture.txt", b"local index for second physical collection"), 202)["id"]
    ready(lab, prior, old_doc)
    url = channel(lab, "embed-delete-" + tag(), "embedding")
    collection = library(lab)["id"]
    document = checked(upload(lab, collection, "runbook.txt", ERR.encode()), 202)["id"]
    original = ready(lab, collection, document)
    relative = lab.sql("select storage_path from kb_documents where id=%s", document)[0]["storage_path"]
    path = Path(os.environ["GW_KB_STORAGE_DIR"]) / relative
    try:
        checked(lab.mock.put("/rag-fixture/embedding-delay", json={"seconds": 2}))
        number = checked(lab.mock.get("/rag-fixture/calls"))["embeddings"]
        checked(lab.cp.post(DOC + str(document) + "/reindex", headers=lab.admin), 202)
        wait_for(lambda: checked(lab.mock.get("/rag-fixture/calls"))["embeddings"] > number)
        checked(lab.mock.put("/rag-fixture/embedding-delay", json={"seconds": 0}))
        current = find_doc(lab, collection, document)
        assert current["status"] == "INDEXING" and current["active_index_version"] == 1
        assert checked(search(lab, ERR, collection, top_k=1))["hits"][0]["document_id"] == document
        repeated = checked(lab.cp.post(f"/internal/kb/documents/{document}/status", headers=lab.internal,
                           json={"status": "READY", "index_version": 1}))
        assert repeated == {"applied": True}
        ready(lab, collection, document, 2)
        wait_for(lambda: points(lab, document, version=1) == 0
                 and not lab.sql("select id from kb_chunks where document_id=%s and index_version=1", document))

        # 给本轮其余 profile 各放入一个历史点，验证真实部分清理不依赖物理集合遍历顺序。
        prefix = os.environ["GW_QDRANT_PREFIX"] + "rag_"
        active_name = prefix + sha256(original["embedding_profile"].encode()).hexdigest()[:12]
        with httpx.Client(base_url=os.environ["GW_QDRANT_URL"], trust_env=False) as q:
            # 历史点用查询向量构造，故其原始分数更高。Top-1 仍给当前点，证明过滤在召回前。
            adversary = ERR + " extra"
            model = original["embedding_profile"].split(":", 1)[1].rsplit("@", 1)[0]
            embedding = checked(lab.mock.post("/v1/embeddings", json={"model": model, "input": [adversary]}))
            stale = {"id": 1000000000 + document, "vector": embedding["data"][0]["embedding"],
                     "payload": {"collection_id": collection, "document_id": document, "index_version": 1}}
            checked(q.put(f"/collections/{active_name}/points?wait=true", json={"points": [stale]}))
            result = checked(search(lab, adversary, collection, top_k=1, candidate_k=1))["hits"]
            assert result[0]["chunk_id"] != stale["id"] and result[0]["vector_rank"] == 1
            checked(q.post(f"/collections/{active_name}/points/delete?wait=true", json={"points": [stale["id"]]}))
            for item in checked(q.get("/collections"))["result"]["collections"]:
                name = item["name"]
                if name.startswith(prefix) and name != active_name:
                    dim = checked(q.get(f"/collections/{name}"))["result"]["config"]["params"]["vectors"]["size"]
                    point = {"id": 1000000000 + document, "vector": [1.0] + [0.0] * (dim - 1),
                             "payload": {"collection_id": collection, "document_id": document, "index_version": 1}}
                    checked(q.put(f"/collections/{name}/points?wait=true", json={"points": [point]}))
        before = points(lab, document)
        assert before >= 2
        checked(lab.mock.put("/rag-fixture/purge-failure", json={"fail_after": 1}))
        checked(lab.cp.delete(DOC + str(document), headers=lab.admin), 502, "RAG_PURGE_FAILED")
        assert points(lab, document) == before - 1
        assert path.exists() and find_doc(lab, collection, document)["status"] == "DELETING"
        assert checked(search(lab, ERR, collection))["hits"] == []
        checked(lab.cp.delete(DOC + str(document), headers=lab.admin))
        assert not path.exists() and points(lab, document) == 0
        assert not lab.sql("select id from kb_chunks where document_id=%s", document)

        in_flight = checked(upload(lab, collection, "cancel.txt", b"CANCEL-RAG-132"), 202)["id"]
        ready(lab, collection, in_flight)
        checked(lab.mock.put("/rag-fixture/embedding-delay", json={"seconds": 1.5}))
        number = checked(lab.mock.get("/rag-fixture/calls"))["embeddings"]
        checked(lab.cp.post(DOC + str(in_flight) + "/reindex", headers=lab.admin), 202)
        wait_for(lambda: checked(lab.mock.get("/rag-fixture/calls"))["embeddings"] > number)
        checked(lab.cp.delete(DOC + str(in_flight), headers=lab.admin, timeout=12))
        status = checked(lab.cp.post(f"/internal/kb/documents/{in_flight}/status", headers=lab.internal,
                         json={"status": "READY", "index_version": 2}))
        assert status == {"applied": False, "cleanup_required": True}
        assert not points(lab, in_flight)
        assert not lab.sql("select id from kb_chunks where document_id=%s", in_flight)
        assert original["active_index_version"] == 1
    finally:
        checked(lab.mock.put("/rag-fixture/embedding-delay", json={"seconds": 0}))
        checked(lab.cp.delete(url, headers=lab.admin))


def test_query_citations_and_zero_billing(lab):
    collection = library(lab)["id"]
    document = checked(upload(lab, collection, "evidence.txt", (ERR + " needs one retry").encode()), 202)["id"]
    ready(lab, collection, document)
    model = "rag-chat-" + tag()
    lab.channel(model, upstream_model="private-mock")
    key, auth = lab.key(allowed_models=[model])
    def payload(query, stream):
        return {"collection_ids": [collection], "model": model, "query": query, "stream": stream}
    before = checked(lab.mock.get("/rag-fixture/calls"))["chat"]
    refusal = checked(lab.ai.post(QUERY, headers=auth, json=payload("xenolith pollen volcano", False)))
    assert refusal["grounded"] is False and refusal["citations"] == []
    refused_stream = lab.ai.post(QUERY, headers=auth, json=payload("xenolith pollen volcano", True))
    assert refused_stream.text.startswith("event: citations\n") and "[DONE]" in refused_stream.text
    assert checked(lab.mock.get("/rag-fixture/calls"))["chat"] == before
    assert lab.balance(key["id"]) == (0, 0)

    response = lab.ai.post(QUERY, headers=auth, json=payload(ERR, False))
    grounded = checked(response)
    assert grounded["citations"][0]["ref_index"] == 1 and grounded["citations"][0]["document_id"] == document
    assert grounded["grounded"] and "[1]" in grounded["choices"][0]["message"]["content"]
    assert lab.row(response.headers["x-request-id"])["total_tokens"] == 6

    response = lab.ai.post(QUERY, headers=auth, json=payload(ERR, True))
    assert response.text.startswith("event: citations\n") and "[1]" in response.text and "[DONE]" in response.text
    assert lab.row(response.headers["x-request-id"])["status"] == "SUCCESS"
    assert lab.balance(key["id"]) == (12, 2)

    for mode, expected in (("empty", "EMPTY_STREAM"), ("eof", "UPSTREAM_ERROR"), ("heartbeat", "HEARTBEAT_ONLY")):
        checked(lab.mock.put("/rag-fixture/chat-fault", json={"mode": mode, "tag": tag()}))
        response = lab.ai.post(QUERY, headers=auth, json=payload(ERR, True))
        assert response.text.startswith("event: citations\n") and "event: error" in response.text
        row = lab.row(response.headers["x-request-id"])
        assert row["status"] == expected and row["total_tokens"] == 0
        if mode != "eof":
            assert row["ttft_ms"] is None
    marker = tag()
    checked(lab.mock.put("/rag-fixture/chat-fault", json={"mode": "abort", "tag": marker}))
    with lab.ai.stream("POST", QUERY, headers=auth, json=payload(ERR, True)) as response:
        assert next(response.iter_lines()) == "event: citations"
        request_id = response.headers["x-request-id"]
        wait_for(lambda: checked(lab.mock.get("/observed/" + marker)).get("model"))
    assert lab.row(request_id)["status"] == "CLIENT_ABORTED"
    assert lab.balance(key["id"]) == (12, 2)


def test_pending_and_indexing_recover_on_restart(lab):
    # 后续阶段用独立归档路径也能执行原样的重启与索引断言。
    assert os.environ.get("GW_QA_RAG_RUN") or os.environ.get("GW_QA_AGENT_RUN"), "Use a unique isolated QA run"
    collection = library(lab)["id"]
    first = checked(upload(lab, collection, "stable.txt", b"recovery known working"), 202)["id"]
    second = checked(upload(lab, collection, "not-published.txt", b"second unused"), 202)["id"]
    for doc in (first, second):
        ready(lab, collection, doc)
    # 仅在隔离测试机指定重启脚本，禁止把测试指向正常服务。
    cmd = [sys.executable, str(Path(os.environ["GW_QA_CTL"]).resolve(strict=True))]
    subprocess.run([*cmd, "stop", "--qa"], check=True, timeout=90)
    try:
        # 模拟重启前已持久化的两种未终态，第二份从未发布生效版本。
        lab.sql("update kb_documents set status='INDEXING', latest_index_version=2 where id=%s", first)
        lab.sql("update kb_documents set status='PENDING', active_index_version=0 where id=%s", second)
    finally:
        subprocess.run([*cmd, "start", "--qa"], check=True, timeout=105)
    old = find_doc(lab, collection, first)
    interrupted = find_doc(lab, collection, second)
    assert (old["status"], old["active_index_version"], old["error_code"]) == ("READY", 1, "REINDEX_INTERRUPTED")
    assert (interrupted["status"], interrupted["active_index_version"], interrupted["error_code"]) == (
        "FAILED", 0, "INTERRUPTED_ON_RESTART",
    )
    assert all(hit["document_id"] == first for hit in checked(search(lab, "recovery", collection))["hits"])
