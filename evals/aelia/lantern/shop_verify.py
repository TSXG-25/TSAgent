"""Run only the pinned game's JS with a minimal DOM. No claims about rendered pixels."""
import hashlib
import re
from pathlib import Path
import subprocess

BASELINE = "ac24a57b4e03a7de77ba5efff5b0980fb2301d18d4b684815d2182d0af7db3f6"

DOM = """
const elements = {};
const document = {
  addEventListener(){}, querySelectorAll(){return []},
  getElementById(id) {
    return elements[id] ??= {style:{}, classList:{add(){},remove(){}}};
  }
};
"""
SHOP = """
const assert = require('node:assert/strict');
const el = id => document.getElementById(id);
const states = [];
function check(gold, bank, interest, caption, disabled) {
  const grid = el('shop-grid').innerHTML;
  const cards = grid.split('<button ').slice(1);
  assert.equal(cards.length,4);
  const heal = cards[3];
  assert(heal.includes('灯火疗愈'));
  assert(heal.includes('💰 12 金 · '+caption));
  assert.equal(heal.split('>')[0].includes('disabled'), disabled);
  assert.equal(el('shop-gold').textContent, gold);
  assert.equal(el('shop-bank').textContent, bank);
  assert.equal(el('shop-relic-count').textContent, 0);
  assert.equal(el('interest-note').textContent, '下场结算预计利息 +'+interest+' 金（当前存款 '+bank+'）。');
  states.push([gold,bank,interest,caption,disabled]);
}
function fresh(){
  initRng(123); initGameState(123); G.gold=20; G.hp=46;
  openShop(); check(20,0,0,'点击购买',false);
}
fresh(); buyItem(3); check(8,0,0,'已售出',true);
fresh(); el('bank-amount').value='10'; adjustBank('deposit'); check(10,10,1,'金币不足',true);
el('bank-amount').value='10'; adjustBank('withdraw'); check(20,0,0,'点击购买',false);
console.log(JSON.stringify(states));
"""


def verify(html: bytes, original: bytes, *, baseline=False):
    if hashlib.sha256(original).hexdigest() != BASELINE:
        raise ValueError("Wrong Lantern baseline")
    prefix, suffix = original.split(b"</style>", 1)
    before, after = html.split(b"</style>", 1)
    if not before.startswith(prefix) or after != suffix:
        raise ValueError("Only appending to the original stylesheet is allowed")
    extra = before[len(prefix):].strip()
    if not baseline:
        css = re.sub(rb"/\*.*?\*/", b"", extra, flags=re.S).strip()
        # The confirmed format is flat descendant rules, no nested or external resources.
        if not re.fullmatch(rb"(?:#shop-screen\s+[^{}]+\{[^{}]+\}\s*)+", css) or re.search(
                rb"[<>@\\]|url\s*\(|image-set\s*\(", css, re.I):
            raise ValueError("Expected flat shop CSS additions")
        for selectors in re.findall(rb"([^{}]+)\{", css):
            for selector in selectors.split(b","):
                if not re.match(rb"#shop-screen\s+[.#a-zA-Z]", selector.strip()):
                    raise ValueError("CSS selector must target a shop descendant")
    script = original.decode().split("<script>")[1].split("</script>")[0]
    return subprocess.check_output(["node", "-"], input=DOM + script + SHOP, text=True, timeout=12)


if __name__ == "__main__":
    print(verify(Path("index.html").read_bytes(), Path("baseline.html").read_bytes()))
