"""Raw partwise XML for testing before music21 normalization."""

METER = """<attributes><divisions>2</divisions><time><beats>3</beats>
<beat-type>4</beat-type></time><staves>2</staves></attributes>"""
TREBLE = "<note><pitch><step>C</step><octave>4</octave></pitch><duration>6</duration><voice>1</voice></note>"
BASS = """<backup><duration>6</duration></backup><note><rest measure="yes"/>
<duration>6</duration><voice>5</voice><staff>2</staff></note>"""


def score(bars):
    return f'<score-partwise><part id="P1">{bars}</part></score-partwise>'
