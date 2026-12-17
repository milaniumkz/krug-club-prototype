"""Rebuild MP4 chapter updates from the original assets and verify every lesson."""
import hashlib
import json
import shutil
import subprocess
import zipfile
from pathlib import Path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def package(media, course, archive, originals=None):
    manifest = json.loads((media / 'manifest.json').read_text())
    assert manifest['count'] == len(manifest['lessons']) == 45
    course.mkdir(exist_ok=True)
    for source in media.iterdir():
        if source.is_file() and source.name not in ('.git', 'verification.json'):
            shutil.copyfile(source, course / source.name)
    for lesson in manifest['lessons']:
        lesson_id = lesson['id']
        video = course / (lesson_id + '.mp4')
        if not video.exists():
            original = originals / video.name
            shutil.copyfile(original, video)
            if digest(video) != lesson['sha256']:
                patch = media / 'chapters' / (lesson_id + '.patch')
                subprocess.run(['git', 'apply', '-p2', str(patch.resolve())], cwd=course, check=True)
        assert digest(video) == lesson['sha256'], video
    assert len(list(course.glob('*.mp4'))) == 45
    assert (course / 'QMETplus_Video_Catalog.html').read_text().count('class="card"') == 45
    with zipfile.ZipFile(archive, 'w') as z:
        for file in sorted(course.iterdir()):
            z.writestr(zipfile.ZipInfo(file.name, (2026, 12, 17, 0, 0, 0)), file.read_bytes())
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
    print(digest(archive))


if __name__ == '__main__':
    package(Path('media'), Path('course'), Path('QMETplus_Training_All.zip'), Path('originals'))
