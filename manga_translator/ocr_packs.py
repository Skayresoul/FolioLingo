"""Trusted OCR language data shared by the installer and offline reader."""

from functools import lru_cache
import hashlib
from pathlib import Path

# Apache-2.0, https://github.com/tesseract-ocr/tessdata_fast
REVISION = "87416418657359cb625c412a48b6e1d6d41c29bd"
PACKS = {
    "eng": (4113088, "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2"),
    "rus": (3861738, "e16e5e036cce1d9ec2b00063cf8b54472625b9e14d893a169e2b0dedeb4df225"),
    "jpn": (2471260, "1f5de9236d2e85f5fdf4b3c500f2d4926f8d9449f28f5394472d9e8d83b91b4d"),
    "jpn_vert": (3037480, "bf1e2640954691797e2dc14f38533e601b59ee37958698ae0f0b81dc6f09c71b"),
    "chi_sim": (2469156, "a5fcb6f0db1e1d6d8522f39db4e848f05984669172e584e8d76b6b3141e1f730"),
    "chi_tra": (2366642, "529c5b5797d64b126065cd55f2bb4c7fd7b15790798091b1ff259941a829330b"),
    "chi_sim_vert": (1927902, "20590de84725bab69cde93bd6e8ed360a13cc5421a7e7364ddeb93e9af53d6da"),
    "chi_tra_vert": (1824756, "1df02a4b210e5c217b783819538b63e9dfe6904e2b5e53b62664f1b9f7a989d0"),
    "kor": (1677415, "6b85e11d9bbf07863b97b3523b1b112844c43e713df8b66418a081fd1060b3b2"),
    "kor_vert": (1113715, "c28f19dee36927baba5215fb793a3c00fff3ef2cfbcaa100122401d8f4374869"),
    "ukr": (3825102, "d59e53e2bded32f4445f124b4b00240fcac7e8044c003ab822ccb94f0b3db59b"),
    "fra": (1130365, "ced037562e8c80c13122dece28dd477d399af80911a28791a66a63ac1e3445ca"),
    "spa": (2294433, "6f2e04d02774a18f01bed44b1111f2cd7f3ba7ac9dc4373cd3f898a40ea6b464"),
    "deu": (1525436, "19d219bbb6672c869d20a9636c6816a81eb9a71796cb93ebe0cb1530e2cdb22d"),
    "ita": (2701314, "b8f89e1e785118dac4d51ae042c029a64edb5c3ee42ef73027a6d412748d8827"),
    "por": (1982756, "c4932b937207a9514b7514d518b931a99938c02a28a5a5a553f8599ed58b7deb"),
    "tur": (4550554, "7393381111e1152420fc4092cb44eef4237580d21b92bf30d7d221aad192c6b7"),
    "ara": (1432056, "e3206d3dc87fd50c24a0fb9f01838615911d25168f4e64415244b67d2bb3e729"),
    "pol": (4765518, "c4476cdbc0e33d898d32345122b7be1cbf85ace15f920f06c7714756e1ef79b2"),
    "vie": (531275, "79df64caf7bcfb2a27df5042ecb6121e196eada34da774956995747636d5bfa1"),
    "ind": (1122661, "69786901da87ab8766c1ea7fbb10b28f2110c14da3f6c8f2735df131fba95d88"),
    "tha": (1072600, "294227cc2d1292b0acb28d61d4115c88252b96d466ca90b417cf4cf0c67bf07c"),
    "hin": (1122751, "4c73ffc59d497c186b19d1e90f5d721d678ea6b2e277b719bee4e2af12271825"),
    "heb": (961404, "11f9e43ab227f786352a50f75c94c2e9906f1baba86d93276da19da7ce0904db"),
}


@lru_cache(maxsize=64)
def _matches(path: Path, checksum: str, identity: tuple) -> bool:
    # Reuse a digest while reading many pages, invalidating on file replacement.
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(256 * 1024), b""):
            digest.update(block)
    return digest.hexdigest() == checksum


def verified(path: Path, language: str) -> bool:
    size, checksum = PACKS[language]
    try:
        info = path.stat()
        return (info.st_size == size and not path.is_symlink() and path.is_file()
                and _matches(path, checksum, (info.st_ino, info.st_mtime_ns, info.st_ctime_ns)))
    except OSError:
        return False


def available(folder: Path) -> list[str]:
    if not folder.is_dir():
        return []
    return [code for code in PACKS if verified(folder / (code + ".traineddata"), code)]
