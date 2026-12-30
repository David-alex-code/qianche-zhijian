"""热点坐标读取的固定测试：python scripts/test_locate.py"""
from locate import read_boxes

A, B = [268.0, 107.0, 719.0, 793.0], [10.0, 20.0, 110.0, 220.0]
a, b = "[268, 107, 719, 793]", "[10, 20, 110, 220]"
CASES = [
    ('```json\n[\n\t{"bbox_2d": %s, "label": "眼睛"},\n\t{"bbox_2d": %s, "label": "绳带"}\n]\n```' % (a, b), ["绳带", "眼睛"], [B, A]),
    ('[{"bbox_2d": %s, "label": "眼睛"}]' % a, ["绳带", "眼睛"], [None, A]),
    ('[{"bbox_2d": %s, "label": "塑料眼睛"}]' % a, ["眼睛"], [A]),
    ('[{"bbox_2d": %s, "label": "塑料眼睛"}]' % a, ["绳带", "眼睛"], [None, None]),
    ('[{"bbox_2d": %s, "label": "眼睛"}, {"bbox_2d": %s, "label": "眼睛"}]' % (a, b), ["眼睛"], [A]),
    ('{"boxes": [{"n": 1, "box": %s}, {"n": 2, "box": null}]}' % a, ["绳带", "眼睛"], [A, None]),
    ('{"boxes": [{"n": 2, "box": %s}, {"n": 9, "box": [1, 1, 99, 99]}]}' % b, ["绳带", "眼睛"], [None, B]),
    ('[{"bbox_2d": [0, 0, 1000, 1000], "label": "眼睛"}]', ["眼睛"], [None]),
    ('[{"bbox_2d": [500, 500, 400, 400], "label": "眼睛"}]', ["眼睛"], [None]),
    ('[{"bbox_2d": [1, 2, 3], "label": "眼睛"}]', ["眼睛"], [None]),
    ("看不清", ["眼睛"], [None]),
    ("[]", ["眼睛"], [None]),
]


def test_read():
    for text, names, want in CASES:
        assert read_boxes(text, names) == want, (text, read_boxes(text, names))


if __name__ == "__main__":
    test_read()
    print(f"{len(CASES)} 条全部通过")
