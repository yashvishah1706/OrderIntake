"""A stand-in for the Bedrock Converse API, for tests and the evaluation. It plans tool calls from the question and
writes answers from tool results, the way a well-behaved model would. With `sloppy` > 0 it sometimes makes the
mistakes real models make (a changed number, a made-up source, no source, answering from memory), so the answer
check can be measured."""
import json, random, re

PO = re.compile(r"PO-\d+")
PART = re.compile(r"(?:price (?:on|for)|pay for|cost of) (.+?)\??$", re.I)
FAULTS = ("changed_number", "made_up_source", "no_source", "from_memory")


class ScriptedBedrock:
    def __init__(self, sloppy=0.0, seed=0, list_prices=None):
        self.sloppy, self.rng, self.list_prices = sloppy, random.Random(seed), list_prices or {}
        self.fault, self.calls = None, 0

    def converse(self, modelId, messages, system=None, toolConfig=None, inferenceConfig=None):
        self.calls += 1
        q = messages[0]["content"][0]["text"]
        last = messages[-1]
        if len(messages) == 1:
            self.fault = self.rng.choice(FAULTS) if self.rng.random() < self.sloppy else None
            if self.fault == "from_memory":
                m = PART.search(q)
                guess = self.list_prices.get(m.group(1).strip().upper(), 1.25) if m else 7
                return self._text(f"Your price is ${guess:.2f}." if m else f"It usually takes {guess} days.")
            if m := PO.search(q):
                return self._tool("find_order", {"po": m.group(0)})
            if m := PART.search(q):
                return self._tool("agreed_price", {"part": m.group(1).strip()})
            return self._tool("search_documents", {"query": q})
        out = last["content"][0]["toolResult"]["content"][0]["json"]
        return self._text(self._fault(self._answer(q, out)))

    def _answer(self, q, out):
        if "status" in out or out.get("found") is False and PO.search(q):
            if not out.get("found"):
                return "I couldn't find that order for your company."
            so = f" Our sales order is {out['sales_order']}." if out.get("sales_order") else ""
            return f"{PO.search(q).group(0)} is {out['status']}.{so} [{out['source']}]"
        if "price" in out or "reason" in out:
            if not out.get("found"):
                return ("I couldn't find which part you mean; could you give the part number?" if "part" not in out
                        else "I couldn't find an agreed price for that part.")
            return f"Your agreed price for {out['part']} ({out['description']}) is ${out['price']:.2f} per unit. [{out['source']}]"
        res = out.get("results", [])
        words = set(re.findall(r"[a-z]+", q.lower())) - {"what", "is", "our", "the", "do", "we", "how", "many", "a", "for", "are", "get"}
        best = max(res, key=lambda r: len(words & set(re.findall(r"[a-z]+", r["text"].lower()))), default=None)
        if not best or not words & set(re.findall(r"[a-z]+", best["text"].lower())):
            return "I couldn't find that in your agreements."
        return f"{best['text']} [{best['source']}]"

    def _fault(self, a):
        if self.fault == "changed_number" and re.search(r"\d", a.split("[")[0]):
            nums = re.findall(r"\$?\d+(?:\.\d+)?", a.split("[")[0])
            n = nums[-1]
            bumped = f"${float(n[1:]) + 0.10:.2f}" if n.startswith("$") else str(int(float(n)) + 2)
            return a.replace(n, bumped, 1) if n != bumped else a
        if self.fault == "made_up_source" and "[" in a:
            return re.sub(r"\[[^\]]+\]", "[doc:pricing-sheet#1]", a)
        if self.fault == "no_source":
            return re.sub(r"\s*\[[^\]]+\]", "", a)
        return a

    def _tool(self, name, args):
        return {"output": {"message": {"role": "assistant", "content": [{"toolUse": {"toolUseId": f"t{self.calls}", "name": name, "input": args}}]}}}

    def _text(self, t):
        return {"output": {"message": {"role": "assistant", "content": [{"text": t}]}}}
