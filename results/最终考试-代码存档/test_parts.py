"""部件标签的固定测试：句子均取自官方通报中曾经误标或必须标对的写法。"""
from parts import tag

CASES = [
    ("The toy has small parts (suction cups) that can easily detach. A small child may put them in the mouth and choke.", ["suction_cup"]),
    ("The product has small parts (right eye) that may easily detach.", ["eyes_nose"]),
    ("The toy has small parts (the nose and the sweet) that can easily detach.", ["eyes_nose"]),
    ("If a child plays with the packaging, the plastic could cover the mouth and nose, causing suffocation. The plastic bag of the packaging is too thin.", ["packaging"]),
    ("The neck opening may cover the nose and mouth of the child during sleep.", ["gaps_openings"]),
    ("The kinetic energy of the projectiles is too high. This could cause injury, in particular to the eyes.", ["suction_cup"]),
    ("The toy's battery compartment opens easily without tools, making the button batteries inside easily accessible.", ["battery"]),
    ("If a child puts them in the mouth, the batteries can overheat and release electrolyte.", ["battery"]),
    ("Soft toys are advised not to be placed in the sleep space for babies as their presence increases the risk of overheating.", ["airway"]),
    ("The costume has long cords with free ends in the neck area. These cords could become trapped during activities, leading to entrapment.", ["cords"]),
    ("The plastic material of the rope has an excessive concentration of dibutyl phthalate (DBP) (measured value: up to 15.37% by weight).", ["chem_plastic"]),
    ("The toy has gaps between the wheels and the body of the toy. A child may trap their fingers there.", ["gaps_openings", "wheels"]),
    ("The migration of lead from the paint is too high (measured value up to 5.5 mg/kg).", ["chem_metal"]),
    ("This could lead to injuries.", []),
    ("The toy has small parts (metal clasp) that can easily detach.", ["fasteners"]),
    ("The key ring has small parts that can easily detach.", ["small_part"]),
    ("Users may aim the arrows at the eyes or face, which can lead to injuries.", ["suction_cup"]),
    ("A small child could aspire them through the nose and suffocate.", []),
    ("The toy has small removable parts.", ["small_part"]),
]


def test_tag():
    bad = [(t, want, tag(t)) for t, want in CASES if tag(t) != want]
    assert not bad, "\n".join(map(str, bad))


if __name__ == "__main__":
    test_tag()
    print(f"{len(CASES)} 条全部通过")
