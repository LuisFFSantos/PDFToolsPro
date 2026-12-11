"""Opt-in workaround for empty DOCX spacers overflowing before section breaks.

Never reserialize OOXML: replace only the eligible spacing element's byte span.
All text, tables, section definitions, relationships and other ZIP parts survive
unchanged. This is not a general Word layout normalizer or a blank-page remover.
"""
from __future__ import annotations

import io
import re
import zipfile
import xml.etree.ElementTree as ET
from xml.parsers import expat

_W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
_MAX_XML = 8 * 1024 * 1024
_MAX_EXPANDED = 128 * 1024 * 1024
_PROP_NAMES = {'pStyle', 'spacing', 'rPr'}
_RUN_PROP_NAMES = {'b', 'bCs', 'i', 'iCs', 'sz', 'szCs', 'rFonts', 'color', 'lang'}


def _spans(xml: bytes) -> list[tuple[int, int]]:
    """Element preorder byte spans, with bounded parsing and no DTD/entities."""
    parser = expat.ParserCreate(namespace_separator='}')
    spans: list[list[int]] = []
    stack: list[int] = []
    opening_tag = re.compile(br'''<(?:"[^"]*"|'[^']*'|[^'">])*?>''')

    def forbidden(*args):
        raise ValueError('DTD/entities are not supported')

    def start(name, attrs):
        if len(stack) >= 128 or len(spans) >= 500_000:
            raise ValueError('XML complexity limit')
        pos = parser.CurrentByteIndex
        opening = opening_tag.match(xml, pos)
        if opening is None:
            raise ValueError('Invalid opening tag')
        stack.append(len(spans))
        spans.append([pos, opening.end() if opening[0].endswith(b'/>') else 0])

    def end(name):
        index = stack.pop()
        if spans[index][1]:  # self-closing tag: its end is already exact
            return
        pos = parser.CurrentByteIndex
        spans[index][1] = xml.index(b'>', pos) + 1

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.StartDoctypeDeclHandler = forbidden
    parser.EntityDeclHandler = forbidden
    parser.ExternalEntityRefHandler = forbidden
    parser.Parse(xml, True)
    return [(a, b) for a, b in spans]


def _empty_paragraph(paragraph: ET.Element, *, section: bool = False) -> ET.Element | None:
    """Accept only a paragraph mark, not runs, bookmarks, fields or drawings."""
    if paragraph.tag != _W + 'p' or (paragraph.text or '').strip():
        return None
    if len(paragraph) != 1 or paragraph[0].tag != _W + 'pPr':
        return None
    properties = paragraph[0]
    allowed = {_W + name for name in _PROP_NAMES}
    if section:
        allowed.add(_W + 'sectPr')
    if (properties.text or '').strip():
        return None
    names = [e.tag for e in properties]
    if len(names) != len(set(names)):
        return None
    for element in properties:
        if element.tag not in allowed or (element.tail or '').strip():
            return None
        if element.tag == _W + 'rPr' and any(
            child.tag not in {_W + n for n in _RUN_PROP_NAMES} for child in element
        ):
            return None
    return properties


def _has_package_signatures(archive: zipfile.ZipFile) -> bool:
    """Detect OPC signatures by relationship TYPE, never by target directory.

    Invalid/oversized relationship XML fails closed: leave that DOCX untouched.
    Parsing is bounded, does not build a tree, and forbids DTDs/entities.
    """
    rel_ns = 'http://schemas.openxmlformats.org/package/2006/relationships}'
    sig_prefix = 'http://schemas.openxmlformats.org/package/2006/relationships/digital-signature/'
    total = 0
    for item in archive.infolist():
        if not item.filename.lower().endswith('.rels'):
            continue
        total += item.file_size
        if item.file_size > 256 * 1024 or total > 2 * 1024 * 1024:
            return True
        parser = expat.ParserCreate(namespace_separator='}')
        signed = False
        nodes = 0

        def start(name, attrs):
            nonlocal signed, nodes
            nodes += 1
            if nodes > 4096:
                raise ValueError('Relationship complexity limit')
            if nodes == 1 and name != rel_ns + 'Relationships':
                raise ValueError('Unsupported relationships root')
            if name == rel_ns + 'Relationship' and attrs.get('Type', '').startswith(sig_prefix):
                signed = True

        def forbidden(*args):
            raise ValueError('DTD/entities are not supported')

        parser.StartElementHandler = start
        parser.StartDoctypeDeclHandler = forbidden
        parser.EntityDeclHandler = forbidden
        parser.ExternalEntityRefHandler = forbidden
        try:
            parser.Parse(archive.read(item), True)
        except (expat.ExpatError, ValueError):
            return True
        if signed:
            return True
    return False


def prepare_docx_section_spacing(data: bytes) -> tuple[bytes, int]:
    """Prepare a COPY, only on explicit request; unsupported input is a no-op.

    Eligible: a genuinely empty body paragraph with positive space-before,
    immediately preceding a genuinely empty next-page section-break paragraph.
    Odd/even/continuous breaks, table cells and content-bearing paragraphs are
    never touched. Signed OOXML and oversized/malformed packages are skipped.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            names = [item.filename for item in infos]
            if (len(infos) > 2048 or len(names) != len(set(names))
                    or names.count('word/document.xml') != 1
                    or any(name.lower().startswith('_xmlsignatures/') for name in names)
                    or sum(item.file_size for item in infos) > _MAX_EXPANDED
                    or any(item.flag_bits & 1 for item in infos)
                    or archive.getinfo('word/document.xml').file_size > _MAX_XML):
                return data, 0
            if _has_package_signatures(archive):
                return data, 0
            xml = archive.read('word/document.xml')
            # Skip UTF-16 and other encodings instead of changing their bytes.
            if b'\x00' in xml or not xml.decode('utf-8-sig'):
                return data, 0
            head = xml.lstrip(b'\xef\xbb\xbf')[:150]
            encoding = re.search(br'encoding\s*=\s*[\'"]([^\'"]+)', head)
            if encoding and encoding[1].lower() not in (b'utf-8', b'utf8'):
                return data, 0
            spans = _spans(xml)
            root = ET.fromstring(xml)
            elements = list(root.iter())
            if len(elements) != len(spans) or root.tag != _W + 'document':
                return data, 0
            positions = {id(element): span for element, span in zip(elements, spans)}
            body = root.find(_W + 'body')
            if body is None:
                return data, 0
            patches = []
            for previous, following in zip(body, list(body)[1:]):
                props = _empty_paragraph(previous)
                next_props = _empty_paragraph(following, section=True)
                if props is None or next_props is None:
                    continue
                section = next_props.find(_W + 'sectPr')
                if section is None:
                    continue
                kind = section.find(_W + 'type')
                if kind is not None and kind.get(_W + 'val') != 'nextPage':
                    continue
                # Comments / processing instructions are intentionally preserved,
                # and their presence makes this paragraph ineligible.
                a, _ = positions[id(previous)]
                _, b = positions[id(following)]
                if b'<!--' in xml[a:b] or b'<?' in xml[a:b]:
                    continue
                spacing = props.find(_W + 'spacing')
                if spacing is None or len(spacing):
                    continue
                if set(spacing.attrib) - {_W + n for n in ('before', 'after', 'line', 'lineRule')}:
                    continue
                value = spacing.get(_W + 'before', '')
                if not value.isascii() or not value.isdecimal() or not 0 < int(value) <= 31680:
                    continue
                start, stop = positions[id(spacing)]
                raw = xml[start:stop]
                # Keep the original element and attribute prefixes. Namespace
                # declarations local to this tag are unsupported, never discarded.
                tag = re.match(br'<([A-Za-z_][\w.:-]*)\b', raw)
                attr = re.search(br'\s([A-Za-z_][\w.-]*):before\s*=', raw)
                if tag is None or attr is None or b'xmlns' in raw:
                    continue
                prefix = attr[1]
                replacement = b'<' + tag[1] + b' ' + b' '.join(
                    prefix + b':' + key + b'="' + val + b'"'
                    for key, val in ((b'before', b'0'), (b'after', b'0'),
                                     (b'line', b'20'), (b'lineRule', b'exact'))
                ) + b'/>'
                patches.append((start, stop, replacement))
            if not patches:
                return data, 0
            chunks = []
            cursor = 0
            for start, stop, replacement in patches:
                chunks.extend((xml[cursor:start], replacement))
                cursor = stop
            chunks.append(xml[cursor:])
            changed = b''.join(chunks)
            # Fail closed if our surgical replacement does not parse.
            ET.fromstring(changed)
            output = io.BytesIO()
            with zipfile.ZipFile(output, 'w') as result:
                result.comment = archive.comment
                for item in infos:
                    result.writestr(item, changed if item.filename == 'word/document.xml' else archive.read(item))
            return output.getvalue(), len(patches)
    except (zipfile.BadZipFile, ET.ParseError, expat.ExpatError, ValueError,
            UnicodeError, OSError, KeyError, RuntimeError, NotImplementedError):
        return data, 0
