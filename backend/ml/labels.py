"""检测类别中文映射。

约定：后端展示用中文，但数据库同时保存英文键（label）与中文（label_cn），
这样换模型、换类别集时历史数据不会变成一堆看不懂的英文。
"""

# COCO 80 类里与本项目演示相关的部分，其余走通用回退
COCO_CN: dict[str, str] = {
    "potted plant": "盆栽植物",
    "apple": "苹果",
    "orange": "橙子",
    "banana": "香蕉",
    "broccoli": "西兰花",
    "carrot": "胡萝卜",
    "person": "人",
    "bird": "鸟",
    "cat": "猫",
    "dog": "狗",
    "bottle": "瓶子",
    "cup": "杯子",
    "chair": "椅子",
    "book": "书",
    "vase": "花瓶",
    "cell phone": "手机",
    "laptop": "笔记本电脑",
    "clock": "时钟",
    "scissors": "剪刀",
    "teddy bear": "玩具熊",
    "bus": "公交车",
    "car": "汽车",
    "truck": "卡车",
    "bicycle": "自行车",
    "motorcycle": "摩托车",
    "train": "火车",
    "bench": "长椅",
    "dining table": "桌子",
    "vase": "花瓶",
    "potted plant": "盆栽植物",
}


def to_cn(label: str) -> str:
    return COCO_CN.get(label, label)
