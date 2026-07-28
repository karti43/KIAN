from __future__ import annotations

import csv
import re
from io import StringIO
from pathlib import Path

from tools.fs import read_file

from .base import Agent, AgentResult


class FinanceAgent(Agent):
    name = "finance"

    def run(self, user_text: str, recent, recalled) -> AgentResult:
        path = self._extract_path(user_text)
        if not path:
            return AgentResult(
                tool_context=(
                    "(no file path detected — finance agent expects a .csv path like "
                    "~/Documents/statement.csv)"
                )
            )
        try:
            text = read_file(path)
        except Exception as e:
            return AgentResult(tool_context=f"(could not read {path}: {e})")
        summary = self._summarize_csv(text)
        return AgentResult(tool_context=f"Parsed {path}:\n{summary}")

    @staticmethod
    def _extract_path(text: str) -> str | None:
        m = re.search(r"(~?/[\w./\-\s]+\.csv)", text)
        return m.group(1).strip() if m else None

    @staticmethod
    def _summarize_csv(text: str) -> str:
        reader = csv.reader(StringIO(text))
        rows = list(reader)
        if not rows:
            return "empty file"
        header = rows[0]
        body = rows[1:]
        amount_col = None
        for i, h in enumerate(header):
            if h.strip().lower() in {"amount", "value", "debit", "credit"}:
                amount_col = i
                break
        total = 0.0
        count = 0
        if amount_col is not None:
            for r in body:
                if amount_col >= len(r):
                    continue
                try:
                    total += float(r[amount_col].replace(",", "").replace("$", ""))
                    count += 1
                except ValueError:
                    continue
        sample = "\n".join(", ".join(r) for r in body[:5])
        return (
            f"rows: {len(body)}\nheader: {header}\n"
            f"amount column: {header[amount_col] if amount_col is not None else 'n/a'}\n"
            f"sum: {total:.2f} across {count} rows\n"
            f"first rows:\n{sample}"
        )
