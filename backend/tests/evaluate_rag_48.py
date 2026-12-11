"""Opt-in local RAG evaluation; read-only Dev Book data, private ignored traces.

Run from backend with PYTHONPATH=., RAG_BENCH_PERRAULT_BOOK_ID set to the
matching Dev Book, LLM_PROVIDER=ollama, STORAGE_BACKEND=local, and an isolated
Neon endpoint guard. No paid model or database write occurs. The output path
must stay in ignored backend/data/rag_quality to avoid publishing book text.
"""

import json, os, time
from pathlib import Path
from urllib.parse import urlparse
from dotenv import load_dotenv
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from app.models import Book, Chapter, SourceUnit, TranslationRevision
from app.services import rag
from app.services.parsers.pdf import extract as pdf_extract
from app.services.lexical_retrieval import bm25_rank_passages

def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)

load_dotenv('.env')
u=make_url(os.environ['DATABASE_URL'])
expected_dev=os.environ['RAG_BENCH_EXPECTED_DEV_ENDPOINT']
require(expected_dev == os.environ['MIGRATION_EXPECTED_ENDPOINT'], 'Expected Dev endpoint mismatch')
require(u.host.split('.')[0].replace('-pooler','') == expected_dev, 'Database endpoint mismatch')
require(os.environ.get('STORAGE_BACKEND') == 'local', 'Local storage required')
require(os.environ.get('LLM_PROVIDER') == 'ollama', 'Local Ollama required')
require(urlparse(os.environ.get('OLLAMA_HOST','http://127.0.0.1:11434')).hostname in {'127.0.0.1','localhost','::1'}, 'Loopback Ollama required')
dataset=Path(os.environ.get('RAG_BENCH_DATASET', 'tests/eval_datasets/rag_benchmark_v2.json'))
bench=json.loads(dataset.read_text(encoding='utf-8'))['cases']
engine=create_engine(os.environ['DATABASE_URL'], connect_args={'options':'-c default_transaction_read_only=on','connect_timeout':5})
from app.services.source_access import unit_text
with Session(engine) as db:
    require(db.scalar(text('SHOW transaction_read_only')) == 'on', 'Read-only transaction required')
    book=db.get(Book,os.environ['RAG_BENCH_PERRAULT_BOOK_ID'])
    require(book is not None, 'Dev reference Book not found')
    chapter=db.scalars(select(Chapter).where(Chapter.book_id==book.id).order_by(Chapter.ordinal)).first()
    require(chapter is not None, 'Dev reference chapter not found')
    units=db.scalars(select(SourceUnit).where(SourceUnit.chapter_id==chapter.id).order_by(SourceUnit.ordinal)).all()
    revs=db.scalars(select(TranslationRevision).where(TranslationRevision.unit_id.in_([x.id for x in units])).order_by(TranslationRevision.revision.desc())).all()
    trans={}
    for rev in revs:
        trans.setdefault(rev.unit_id,rev.translated_text)
    perrault_units=[{'original':unit_text(book,chapter,x),'translated':trans.get(x.id,'')} for x in units]
print('perrault_units',len(perrault_units))
# 2. Load The Last Leaf PDF text
leaf_res = pdf_extract(Path("data/dev-smoke/the-last-leaf.pdf"))
leaf_text = "\n\n".join(b.text for b in leaf_res.blocks)

# 3. Load CJK fixtures
cjk_cases = {c["id"]: c for c in json.loads(Path("tests/eval_datasets/multilingual_rag_v1.json").read_text(encoding="utf-8"))["cases"]}

# Build in-memory corpus units per benchmark book
CORPUS = {
    "perrault": [
        {
            "book_id": "bench-perrault",
            "filename": "C-Le-Petit-Chaperon-Rouge.pdf",
            "chapter": 1,
            "chunk_index": i,
            "source_start": i * 1500,
            "source_end": i * 1500 + len(u["original"]),
            "source_unit_ids": [f"p-{i}"],
            "source_locator": {"page": 1 if i < 3 else (2 if i < 6 else 3)},
            "text": u["original"],
            "translated": u.get("translated") or "",
        }
        for i, u in enumerate(perrault_units)
    ],
    "last_leaf": [
        {
            "book_id": "bench-leaf",
            "filename": "the-last-leaf.pdf",
            "chapter": 1,
            "chunk_index": i,
            "source_start": i * 1500,
            "source_end": i * 1500 + len(chunk),
            "source_unit_ids": [f"l-{i}"],
            "source_locator": {"page": min(7, i + 1)},
            "text": chunk,
            "translated": "",
        }
        for i, chunk in enumerate([leaf_text[j:j+1500] for j in range(0, len(leaf_text), 1500)])
    ],
    "multi_chapter": [
        {
            "book_id": "bench-multi",
            "filename": "long_novel.txt",
            "chapter": ch,
            "chunk_index": (ch - 1) * 4 + k,
            "source_start": ((ch - 1) * 4 + k) * 1800,
            "source_end": ((ch - 1) * 4 + k + 1) * 1800,
            "source_unit_ids": [f"m-{ch}-{k}"],
            "source_locator": {"page": (ch - 1) * 4 + k + 1},
            "text": (
                f"Chương {ch}, phần {k+1}: Nhân vật chính Minh bước vào thành phố cổ với chiếc đồng hồ cũ. "
                + ("Trên hành trình dài qua năm chương, Minh đối mặt với thử thách mất bản đồ và phải học cách tin tưởng đồng đội. " * 14)
                + ("Ở chương 1, Minh rời làng quê lên đường. " if ch == 1 else "")
                + ("Ở chương 2, Minh vượt qua cây cầu gãy trong cơn bão. " if ch == 2 else "")
                + ("Ở chương 3, Minh tìm thấy chìa khóa bí mật dưới tháp chuông — đây là sự kiện bước ngoặt. " if ch == 3 else "")
                + ("Ở chương 5, Minh hoàn thành hành trình và trao lại chiếc đồng hồ cho người giữ tháp ở kết thúc truyện." if ch == 5 else "")
            ),
            "translated": "",
        }
        for ch in range(1, 6)
        for k in range(4)
    ],
    "cjk_ja": [{"book_id": "bench-ja", "filename": "ja.txt", "chapter": 1, "chunk_index": 0, "source_start": 0, "source_end": 100, "source_unit_ids": ["ja-0"], "source_locator": {"page": 1}, "text": cjk_cases["ja_cat_name"]["passage"], "translated": ""}],
    "cjk_ko": [{"book_id": "bench-ko", "filename": "ko.txt", "chapter": 1, "chunk_index": 0, "source_start": 0, "source_end": 100, "source_unit_ids": ["ko-0"], "source_locator": {"page": 1}, "text": cjk_cases["ko_letter"]["passage"], "translated": ""}],
    "cjk_zh_cn": [{"book_id": "bench-zhcn", "filename": "zhcn.txt", "chapter": 1, "chunk_index": 0, "source_start": 0, "source_end": 100, "source_unit_ids": ["zhcn-0"], "source_locator": {"page": 1}, "text": cjk_cases["zh_cn_leaf"]["passage"], "translated": ""}],
    "cjk_zh_tw": [{"book_id": "bench-zhtw", "filename": "zhtw.txt", "chapter": 1, "chunk_index": 0, "source_start": 0, "source_end": 100, "source_unit_ids": ["zhtw-0"], "source_locator": {"page": 1}, "text": cjk_cases["zh_tw_lantern"]["passage"], "translated": ""}],
    "cjk_mul": [
        {"book_id": "bench-mul", "filename": "mul.txt", "chapter": 1, "chunk_index": 0, "source_start": 0, "source_end": 120, "source_unit_ids": ["mul-0"], "source_locator": {"page": 1}, "text": "토끼와 거북이 어느 따뜻한 봄날, 토끼가 자기의 빠른 걸음을 자랑하며 거북이를 놀렸습니다.", "translated": "Thỏ và Rùa vào một ngày mùa xuân ấm áp, thỏ khoe khoang bước chạy nhanh nhẹn của mình và trêu chọc rùa."},
        {"book_id": "bench-mul", "filename": "mul.txt", "chapter": 1, "chunk_index": 1, "source_start": 120, "source_end": 240, "source_unit_ids": ["mul-1"], "source_locator": {"page": 2}, "text": "ウサギは昼寝をしてしまい、カメが先に山の頂上に到着しました。", "translated": "Thỏ ngủ quên giữa đường, còn Rùa kiên trì leo lên tới đỉnh núi trước."},
    ],
}


original_chat=rag.OllamaClient.chat
usage={'prompt':0,'output':0,'calls':0}
def tracked_chat(self,*args,**kwargs):
    response=original_chat(self,*args,**kwargs)
    usage['calls']+=1
    usage['prompt']+=int(getattr(response,'prompt_eval_count',0) or 0)
    usage['output']+=int(getattr(response,'eval_count',0) or 0)
    return response
rag.OllamaClient.chat=tracked_chat
original_generate=rag.generate_answer
trace={}
def tracked_generate(question,context):
    trace['context']=context
    draft=original_generate(question,context)
    trace['draft']=draft.model_dump()
    return draft
rag.generate_answer=tracked_generate
records=[]
for case in bench:
    units=CORPUS[case['book']]
    bid=units[0]['book_id']
    def fake_search(question,book_id,limit=5,**kw):
        cands=[dict(u,score=1.0,search_text=f"{u['text']}\n{u['translated']}") for u in units]
        ranked=bm25_rank_passages(question,cands)
        return (ranked or cands)[:limit]
    rag.search_book=fake_search
    rag._load_translated_unit_texts=lambda db,uids,target_language='Vietnamese':{u['source_unit_ids'][0]:u['translated'] for u in units if u['translated'] and u['source_unit_ids'][0] in uids}
    rag._load_book_units_for_rag=lambda db,b,cv=None:[dict(u,score=1.0) for u in units]
    trace={}
    start=time.perf_counter()
    try:
        result=rag.ask_book(case['question'],bid,limit=5)
        error=None
    except Exception as exc:
        result={}
        error=type(exc).__name__
    elapsed=time.perf_counter()-start
    record={'case':case,'result':result,'draft':trace.get('draft'),'context':trace.get('context'),'latency_seconds':elapsed,'error':error}
    records.append(record)
    if len(records)%8==0: print('completed',len(records),flush=True)
out=Path(os.environ.get('RAG_BENCH_OUTPUT', 'data/rag_quality/local_replay.json'))
require(out.resolve().is_relative_to(Path('data/rag_quality').resolve()), 'Private ignored output required')
out.parent.mkdir(parents=True,exist_ok=True)
out.write_text(json.dumps({'records':records,'usage':usage},ensure_ascii=False,indent=2),encoding='utf-8')
print('trace_written',str(out),'cases',len(records),'calls',usage['calls'],'prompt_tokens',usage['prompt'],'output_tokens',usage['output'])
print('false_abstention',[x['case']['id'] for x in records if x['case']['expected_status']=='answered' and x['result'].get('status')!='answered'])
print('unanswerable_answered',[x['case']['id'] for x in records if x['case']['expected_status']=='insufficient_evidence' and x['result'].get('status')!='insufficient_evidence'])
