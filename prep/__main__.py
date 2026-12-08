"""python -m prep <command>

  fetch                 выгрузить страницы из Buildin в data/raw (нужен BUILDIN_TOKEN)
  build                 разобрать data/raw/*.md в data/cards.json
                        («X (исправлено).md» — полные ответы, «X (кратко).md» — эталон)
  theses [--limit N] [--force]
                        выделить ключевые тезисы эталона через LLM (нужен LLM_API_KEY)
  all                   build + theses
  show N                показать N-ю карточку из cards.json
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from pathlib import Path

from app.config import load_settings
from app.dataset import load_cards

from app.llm import LLMClient
from .pipeline import build, extract_theses, fetch


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    p = argparse.ArgumentParser(prog="python -m prep", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--raw", type=Path, help="папка с md (по умолчанию RAW_DIR или data/raw)")
    p.add_argument("--out", type=Path, help="датасет (по умолчанию DATASET_PATH или data/cards.json)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("fetch")
    sub.add_parser("build")
    sm = sub.add_parser("theses")
    sm.add_argument("--limit", type=int)
    sm.add_argument("--force", action="store_true", help="пересчитать и готовые")
    sub.add_parser("all")
    sh = sub.add_parser("show")
    sh.add_argument("n", type=int)
    args = p.parse_args()

    s = load_settings()
    raw = args.raw or Path(s.raw_dir)
    out = args.out or Path(s.dataset_path)

    def do_fetch() -> None:
        if not (s.buildin_token and s.buildin_root_page_id):
            raise SystemExit("Нужны BUILDIN_TOKEN и BUILDIN_ROOT_PAGE_ID в .env "
                             "(или выгрузи md вручную в " + str(raw) + ")")
        asyncio.run(fetch(s.buildin_token, s.buildin_root_page_id, raw, s.buildin_base_url))

    def do_build() -> None:
        st = build(raw, out)
        print(f"{out}: всего {st['total']} (новых {st['new']}, изменённых {st['changed']}, "
              f"удалённых {st['removed']}); тезисы сохранены у {st['kept_theses']}; "
              f"пар полный+краткий {st.get('paired', 0)}, без полного {st.get('short_only', 0)}, "
              f"склеено цитат {st.get('full_only_merged', 0)}; с уровнем важности {st.get('with_importance', 0)}")

    def do_theses(limit=None, force=False) -> None:
        if not s.llm_api_key:
            raise SystemExit("Нужен LLM_API_KEY в .env")
        client = LLMClient(s.llm_api_key, s.llm_base_url, s.llm_model, s.stt_model)

        async def go():
            try:
                return await extract_theses(out, client, s.llm_delay_s, limit, force, s.theses_model)
            finally:
                await client.aclose()

        ok, failed = asyncio.run(go())
        print(f"Готово: {ok}, ошибок: {failed}" + (" (запусти ещё раз — дообработает)" if failed else ""))

    if args.cmd == "fetch":
        do_fetch()
    elif args.cmd == "build":
        do_build()
    elif args.cmd == "theses":
        do_theses(args.limit, args.force)
    elif args.cmd == "all":
        do_build()
        do_theses()
    elif args.cmd == "show":
        c = load_cards(out)[args.n]
        print(f"[{c.topic} / {c.subtopic}]\nQ: {c.question}\n--- полный ответ ---\n{c.answer_md[:3000]}")
        if c.short_md:
            print("--- кратко ---\n" + c.short_md)
        if c.theses:
            print("--- тезисы ---\n" + "\n".join("• " + t for t in c.theses))


if __name__ == "__main__":
    main()
