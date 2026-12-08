def test_fixtures_have_intended_tags(fixtures_dir, manifest, et):
    paths = [fixtures_dir / rel for rel in manifest]
    tags = sorted({t for entry in manifest.values() for t in entry["tags"]})
    found = dict(zip(manifest, et.read_many(paths, *tags), strict=True))
    wrong = {
        rel: {t: (want, found[rel].get(t)) for t, want in entry["tags"].items() if str(found[rel].get(t)) != str(want)}
        for rel, entry in manifest.items()
    }
    assert {rel: w for rel, w in wrong.items() if w} == {}


def test_pinned_samples_identified(raw, et):
    expected = {
        "nikon.nef": "NEF", "canon.cr3": "CR3", "sony.arw": "ARW", "fujifilm.raf": "RAF",
        "panasonic.rw2": "RW2", "iphone.dng": "DNG", "pixel.dng": "DNG",
        "ultrahdr_motion.jpg": "JPEG", "apple_gainmap.jpg": "JPEG",
    }
    found = et.read_many([raw(n) for n in expected], "File:FileType")
    assert [f["File:FileType"] for f in found] == list(expected.values())
