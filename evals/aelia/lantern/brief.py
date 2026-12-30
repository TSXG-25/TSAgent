"""Primary machine only. Create the public Flash brief once, before delivery."""
import asyncio
from pathlib import Path
import sys

from agent.visual_review import save_json_atomic as save
from agent.project_planning import plan_research

TOPIC = "暖色纸面风格卡牌肉鸽游戏的商店界面，商品售价、可用金币与存款利息的视觉层次。"


async def main(path: Path):
    if path.exists():
        raise FileExistsError(path)
    plan, receipt = await plan_research(TOPIC, focus="首条只看商品价格标签，第二条只看余额位置，第三条只看商品陈列，第四条只看材质。利息是本项目特有需求，不得用它筛选外部案例。")
    save(path, dict(topic=TOPIC, plan=plan.model_dump(), receipt=receipt))


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
