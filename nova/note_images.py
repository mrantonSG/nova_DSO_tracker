"""The images in a rich-text note, and keeping their addresses intact.

Trix writes an image's address twice. The visible copy is the <img src> (and the
<a href> around it); the hidden one is `url` and `href` in the figure's
data-trix-attachment JSON. The page shows the visible copy, but whenever a note
is opened in the editor Trix rebuilds the image from the hidden one, so a wrong
hidden address breaks the picture at the next save.

Sync up to 7.5.0 misread the hidden copy when it sent a note: the receiver got
`nova-file-missing:<name>` there although the visible copy was right. Three
rules undo and prevent that, each changing addresses only, never other text:

* mend(): the hidden address is lost, the visible one is not: copy it over.
* keep_images(): a new version of a note lost an address the stored version
  still has: keep the stored one. Used on every save (guard_note_images) and
  when a sync replaces a note.
* repair_note_images(): the same for the notes already stored, at startup.
"""
import hashlib
import html
import json
import os
import re
from typing import NamedTuple
from urllib.parse import unquote

from sqlalchemy import event, or_, select, update

from nova import config as nova_config
from nova.models import AstroObject, DbUser, JournalSession, Project

MISSING = "nova-file-missing:"

# The rich-text columns that hold notes (sync_engine.RICH_TEXT_COLUMNS without
# image_url, which is one plain address).
NOTE_COLUMNS = {
    AstroObject: ("project_name", "shared_notes"),
    JournalSession: ("notes",),
    Project: ("description_notes", "framing_notes", "processing_notes", "goals"),
}
_LABEL = {AstroObject: "object_name", JournalSession: "date_utc", Project: "name"}

_FIGURE = re.compile(r"<figure\b[^>]*>.*?</figure>", re.S | re.I)
_ATTACHMENT = re.compile(r"""\bdata-trix-attachment=(["'])(.*?)\1""", re.S)
_IMG_SRC = re.compile(r"""<img\b[^>]*?\ssrc=(["'])(.*?)\1""", re.S | re.I)
_LINK_HREF = re.compile(r"""<a\b[^>]*?\shref=(["'])(.*?)\1""", re.S | re.I)
_QUOTE = r"""(?:&quot;|&#34;|")"""
_HIDDEN = {key: re.compile(rf"({_QUOTE}{key}{_QUOTE}\s*:\s*{_QUOTE})(.*?)(?={_QUOTE})", re.S)
           for key in ("url", "href")}
_UPLOAD = re.compile(r"/uploads/([^/\"'\\<>&]+)/([^/\"'\\\s<>&]+)")


class Image(NamedTuple):
    """One Trix image: where its figure is, and its addresses as written."""
    start: int
    end: int
    figure: str
    data: dict
    url: str        # hidden
    href: str       # hidden, "" when there is none
    src: str        # visible
    link: str       # visible, "" when there is none


def _images(text):
    """The images of `text` that are written the way Trix writes them."""
    found = []
    for match in _FIGURE.finditer(text):
        figure = match.group(0)
        attachment = _ATTACHMENT.search(figure)
        shown = _IMG_SRC.findall(figure)
        if attachment is None or len(shown) != 1:
            continue
        try:
            data = json.loads(html.unescape(attachment.group(2)))
        except ValueError:
            continue
        hidden = {key: rx.findall(attachment.group(2)) for key, rx in _HIDDEN.items()}
        if not isinstance(data, dict) or len(hidden["url"]) != 1 or len(hidden["href"]) > 1:
            continue
        link = _LINK_HREF.search(figure)
        found.append(Image(match.start(), match.end(), figure, data, hidden["url"][0][1],
                           hidden["href"][0][1] if hidden["href"] else "",
                           shown[0][1], link.group(2) if link else ""))
    return found


def _name(address):
    """The file name an address ends in, whichever form it has."""
    return re.split(r"[/:]", address)[-1]


def _lost(address):
    return MISSING in address


def _with_address(image, address):
    """The figure naming `address` wherever it named the lost file, or None if
    anything but those addresses would change."""
    lost = _name(image.url)

    def put(rx, group, text):
        def swap(match):
            if _name(match.group(group)) != lost and not _lost(match.group(group)):
                return match.group(0)       # a link to somewhere else
            a, b = match.start(group) - match.start(), match.end(group) - match.start()
            return match.group(0)[:a] + address + match.group(0)[b:]
        return rx.sub(swap, text, count=1)

    attachment = _ATTACHMENT.search(image.figure)
    raw = put(_HIDDEN["href"], 2, put(_HIDDEN["url"], 2, attachment.group(2)))
    figure = (image.figure[:attachment.start(2)] + raw + image.figure[attachment.end(2):])
    figure = put(_LINK_HREF, 2, put(_IMG_SRC, 2, figure))
    try:
        data = json.loads(html.unescape(raw))
    except ValueError:
        return None
    rest = {k: v for k, v in image.data.items() if k not in ("url", "href")}
    if ({k: v for k, v in data.items() if k not in ("url", "href")} != rest
            or data.get("url") != html.unescape(address)):
        return None
    return figure


def _rewrite(text, address_for):
    """`text` with each image moved to address_for(image); None leaves it be."""
    out, last = [], 0
    for image in _images(text):
        address = address_for(image)
        figure = _with_address(image, address) if address else None
        if figure is not None:
            out += [text[last:image.start], figure]
            last = image.end
    return "".join(out) + text[last:] if out else text


def mend(text):
    """Give a lost hidden address back from the visible one of the same image."""
    if not isinstance(text, str) or MISSING not in text:
        return text
    return _rewrite(text, lambda image: image.src if (
        _lost(image.url) and image.src and not _lost(image.src)) else None)


def _details(image):
    """What Trix records about the picture itself (type, size, name), or None if
    there is too little to tell it from another one, as with a pasted image."""
    if not image.data.get("filename") or not image.data.get("filesize"):
        return None
    return tuple(sorted((k, repr(v)) for k, v in image.data.items() if k not in ("url", "href")))


def keep_images(new, old):
    """`new` with the images it lost taken from `old`, the version it replaces.

    An image of `old` is the lost one when it carries the lost file name, or
    when Trix's own details (file name, bytes, type, dimensions) are the same. If that fits
    two different files, nothing is guessed and the address stays lost.
    """
    if not isinstance(new, str) or MISSING not in new:
        return new
    new = mend(new)
    if not isinstance(old, str) or MISSING not in new:
        return new
    known = [image for image in _images(old) if image.src and not _lost(image.src)]

    def find(image):
        if not _lost(image.url):
            return None
        for same in (lambda k: _name(image.url) in (_name(k.url), _name(k.src)),
                     lambda k: _details(image) == _details(k) is not None):
            addresses = {k.src for k in known if same(k)}
            if addresses:
                return addresses.pop() if len(addresses) == 1 else None
        return None

    return _rewrite(new, find)


# --- Saving ---------------------------------------------------------------------

def _on_set(_target, value, old, _initiator):
    if isinstance(value, str) and MISSING in value:
        return keep_images(value, old)
    return value


def guard_note_images():
    """Run keep_images() on every note assigned to a record, from any form, API
    or import. Safe to call more than once."""
    for model, columns in NOTE_COLUMNS.items():
        for column in columns:
            attribute = getattr(model, column)
            if not event.contains(attribute, "set", _on_set):
                event.listen(attribute, "set", _on_set, retval=True, active_history=True)


# --- The repair at startup ---------------------------------------------------------

LOG_PREFIX = "[STARTUP] note images:"
_LOG_LINES = 20


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


class _Files:
    """One user's image files, looked up the way the image route serves them."""

    def __init__(self, user_id, username):
        self.username = username
        self.root = os.path.realpath(nova_config.UPLOAD_FOLDER)
        self.own = os.path.join(self.root, username)
        self.replaced = os.path.join(nova_config.INSTANCE_PATH, "replaced", str(user_id))

    def _inside(self, folder, name):
        path = os.path.realpath(os.path.join(self.root, folder, name))
        return (path if os.path.dirname(path) == os.path.join(self.root, folder)
                and os.path.isfile(path) else None)

    def serves(self, address):
        """The upload address leads to a file; None when it is no upload."""
        match = _UPLOAD.fullmatch(html.unescape(address))
        if match is None:
            return None
        folder, name = unquote(match.group(1)), unquote(match.group(2))
        if folder != self.username and not name.startswith("note_img_"):
            return False
        return bool(self._inside(folder, name) or self._inside(self.username, name))

    def proven(self, name):
        """The address of the file once called `name`, or None without proof.

        Proof is the file itself under that name, still in this user's uploads,
        or its bytes in instance/replaced/ (where a Download moves the old
        files): a synced image is named after its content, so the bytes tell its
        present name, and the file there must hold exactly the same bytes.
        """
        if not name.startswith("note_img_") or name != os.path.basename(name):
            return None
        if self._inside(self.username, name):
            return f"/uploads/{self.username}/{name}"
        digests = set()
        for folder, _dirs, files in os.walk(self.replaced):
            if name in files:
                digests.add(_sha256(os.path.join(folder, name)))
        if len(digests) != 1:
            return None
        digest = digests.pop()
        present = f"note_img_{digest[:12]}.{name.rsplit('.', 1)[-1].lower()}"
        path = self._inside(self.username, present)
        if path and _sha256(path) == digest:
            return f"/uploads/{self.username}/{present}"
        return None


def repair_text(text, files):
    """(repaired text, images repaired, names of the images that stay broken)."""
    broken = []

    def find(image):
        if not _lost(image.url) and files.serves(image.url) is not False:
            return None                                 # fine, or from another host
        if files.serves(image.src):
            return image.src
        address = (files.proven(_name(image.url))
                   if _lost(image.src) or image.src == image.url else None)
        if address is None:
            broken.append(_name(image.url))
        return address

    new = _rewrite(text, find)
    before, after = _images(text), _images(new)
    return new, sum(a.url != b.url or a.src != b.src for a, b in zip(before, after)), broken


def repair_note_images(db):
    """Repair every user's stored notes. Commits; returns (images, notes, broken).

    Bare Core updates, like the other startup repairs: sync_rev and
    sync_changed_at stay, so nothing here looks like an edit. Every install
    repairs its own notes. The WHERE repeats the old text, so a note saved since
    it was read is left alone (the save has its own guard).
    """
    images, notes, broken = 0, 0, []
    names = dict(db.execute(select(DbUser.id, DbUser.username)).all())
    folders = {}
    for model, columns in NOTE_COLUMNS.items():
        table = model.__table__
        for column in columns:
            field = table.c[column]
            rows = db.execute(select(table.c.id, table.c.user_id, field, table.c[_LABEL[model]]).where(
                or_(field.contains("data-trix-attachment", autoescape=True),
                    field.contains(MISSING, autoescape=True)))).all()
            for row_id, user_id, text, label in rows:
                if not names.get(user_id):
                    continue
                files = folders.setdefault(user_id, _Files(user_id, names[user_id]))
                new, count, lost = repair_text(text, files)
                broken += [(names[user_id], table.name, str(label), column, name) for name in lost]
                if not count:
                    continue
                done = db.execute(update(table).where(
                    table.c.id == row_id, field == text).values({column: new})).rowcount
                db.commit()     # note by note: hashing files must not hold the write lock
                if done:
                    images, notes = images + count, notes + 1
    return images, notes, broken


def run_startup_repair(db):
    """repair_note_images() with its log lines."""
    images, notes, broken = repair_note_images(db)
    if images:
        print(f"{LOG_PREFIX} repaired {images} image address(es) in {notes} note(s)")
    if broken:
        print(f"{LOG_PREFIX} {len(broken)} image(s) could not be repaired, their file is not known:")
        for user, table, label, column, name in broken[:_LOG_LINES]:
            print(f"{LOG_PREFIX}   user '{user}' {table} '{label}' {column}: {name}")
        if len(broken) > _LOG_LINES:
            print(f"{LOG_PREFIX}   and {len(broken) - _LOG_LINES} more")
    return images, notes, broken
