from tasks.GameUi.action import sequence
from tasks.GameUi.default_pages import (page_battle, page_battle_prepare, page_battle_result,
                                        page_reward, random_click)
from tasks.GameUi.matcher import all_of, any_of, not_
from tasks.GameUi.page_definition import Page
from tasks.GlobalGame.assets import GlobalGameAssets
from tasks.SixRealms.assets import SixRealmsAssets
from tasks.SixRealms.page import page_pure_buddha_realm, page_sr_open_store

# 净佛刹准备流程：选式神 -> 布阵 -> 金刚杵 -> 大妖威势
page_pb_prepare = Page(any_of(SixRealmsAssets.I_PB_CONFIRM, SixRealmsAssets.I_PB_OPEN60,
                              SixRealmsAssets.I_PB_WEAPON_SELECT, SixRealmsAssets.I_PB_SKILL_SELECT))
# 入口页也有“净佛刹”标题，用开启/继续按钮排除
page_pb_main = Page(
    all_of(
        SixRealmsAssets.I_PB_CHECK_MAIN,
        not_(any_of(SixRealmsAssets.I_PB_START, SixRealmsAssets.I_PB_CONTINUE)),
    ),
    category="pure_buddha",
    priority=25,
)
page_pb_prepare.connect(page_pb_main, sequence(SixRealmsAssets.I_PB_CONFIRM, SixRealmsAssets.I_PB_OPEN60,
                                               SixRealmsAssets.I_PB_WEAPON_SELECT, SixRealmsAssets.I_PB_SKILL_SELECT,
                                               success_index=3),
                        key="page_pb_prepare->page_pb_main")

page_pb_challenge = Page(SixRealmsAssets.I_PB_BATTLE_FIRE, category="pure_buddha", priority=25)

# 宁息之屿：进入后直接离开
page_pb_shop_land = Page(SixRealmsAssets.I_PB_TITLE_SHOP, category="pure_buddha")
page_pb_shop_land.connect(page_pb_main, SixRealmsAssets.I_PB_LAND_EXIT, key="page_pb_shop_land->page_pb_main")

# 神秘之屿：进入后直接离开
page_pb_mistery_land = Page(SixRealmsAssets.I_PB_TITLE_MISTERY, category="pure_buddha")
page_pb_mistery_land.connect(page_pb_main, GlobalGameAssets.I_UI_BACK_BLUE, key="page_pb_mistery_land->page_pb_main")

# 淬炼之屿：点右下角离开
page_pb_temper_land = Page(SixRealmsAssets.I_PB_TITLE_TEMPER, category="pure_buddha")
page_pb_temper_land.connect(page_pb_main, SixRealmsAssets.I_PB_LAND_EXIT, key="page_pb_temper_land->page_pb_main")

# 混沌之屿：宝匣点右下角离开，精英打一场
page_pb_chaos_land = Page(SixRealmsAssets.I_PB_TITLE_CHAOS, category="pure_buddha")
page_pb_chaos_land.connect(page_pb_main, SixRealmsAssets.I_PB_LAND_EXIT, key="page_pb_chaos_land->page_pb_main")
page_pb_chaos_land.connect(page_pb_challenge, SixRealmsAssets.C_NPC_FIRE_CENTER, key="page_pb_chaos_land->page_pb_challenge")
page_pb_challenge.connect(page_pb_chaos_land, GlobalGameAssets.I_UI_BACK_BLUE, key="page_pb_challenge->page_pb_chaos_land")

# 鏖战之屿：标题锚点（「普通」小怪角标是挑战界面的，不能用来认这一页）
page_pb_battle_land = Page(SixRealmsAssets.I_PB_TITLE_BATTLE, category="pure_buddha")
page_pb_battle_land.connect(page_pb_challenge, SixRealmsAssets.C_NPC_FIRE_RIGHT, key="page_pb_battle_land->page_pb_challenge")
page_pb_challenge.connect(page_pb_battle_land, GlobalGameAssets.I_UI_BACK_BLUE, key="page_pb_challenge->page_pb_battle_land")

# 破魔伏诛 BOSS
page_pb_boss = Page(SixRealmsAssets.I_PB_TITLE_BOSS, category="pure_buddha", priority=30)

# 战斗结算后可能回主地图，也可能回合数已满直接跳 BOSS 页
pb_battle_exit = any_of(SixRealmsAssets.I_PB_CHECK_MAIN, SixRealmsAssets.I_PB_TITLE_BOSS)

# 误触唤息商店弹窗时取消返回主地图
page_sr_open_store.connect(page_pb_main, GlobalGameAssets.I_UI_CANCEL, key="page_sr_open_store->page_pb_main")
