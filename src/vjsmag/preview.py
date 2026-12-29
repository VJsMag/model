"""Inspect generated preview metadata without running Jekyll or requesting links."""
from html.parser import HTMLParser
from urllib.parse import urlsplit
from xml.etree import ElementTree


class Preview(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.h1=0
        self.ids=set()
        self.findings=[]
        self.links=[]

    def handle_starttag(self, tag, attrs):
        values=dict(attrs)
        if tag=="h1":
            self.h1+=1
        identifier=values.get("id")
        if identifier:
            if identifier in self.ids:
                self.findings.append("duplicate_id")
            self.ids.add(identifier)
        if tag=="img" and values.get("alt") is None:
            self.findings.append("missing_image_alt")
        if tag=="a" and values.get("href"):
            self.links.append(values["href"])

    def report(self):
        findings=list(self.findings)
        if self.h1!=1:
            findings.append("h1_count")
        for href in self.links:
            target=urlsplit(href)
            if not target.scheme and not target.netloc and not target.path and target.fragment and target.fragment not in self.ids:
                findings.append("missing_local_anchor")
        return tuple(sorted(findings))


def inspect_html(text: str) -> tuple[str,...]:
    if len(text)>1_000_000:
        raise ValueError("preview_limit")
    p=Preview()
    p.feed(text)
    p.close()
    return p.report()


def inspect_xml(text: str) -> bool:
    if len(text)>1_000_000 or "<!" in text:
        return False
    try:
        ElementTree.fromstring(text)
        return True
    except ElementTree.ParseError:
        return False
