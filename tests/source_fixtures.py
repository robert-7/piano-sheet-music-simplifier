"""Raw partwise XML for testing before music21 normalization."""

METER = """<attributes><divisions>2</divisions><time><beats>3</beats>
<beat-type>4</beat-type></time><staves>2</staves></attributes>"""
TREBLE = "<note><pitch><step>C</step><octave>4</octave></pitch><duration>6</duration><voice>1</voice></note>"
BASS = """<backup><duration>6</duration></backup><note><rest measure="yes"/>
<duration>6</duration><voice>5</voice><staff>2</staff></note>"""


def score(bars):
    return f'<score-partwise><part id="P1">{bars}</part></score-partwise>'


BEGIN = '<beam number="1">begin</beam>'
LEAD = (
    "<note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration><voice>1</voice><staff>1</staff>"
    + BEGIN
    + "</note>"
)
TONE = LEAD.replace("<note>", "<note><chord/>").replace(">C<", ">E<")
END = LEAD.replace("begin", "end")
BAR = (
    '<measure number="7">'
    + METER
    + LEAD
    + TONE
    + END
    + "<forward><duration>4</duration></forward>"
    + BASS
    + "</measure>"
)
