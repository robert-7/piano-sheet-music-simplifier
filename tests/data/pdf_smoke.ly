\version "2.24.3"
% Original synthetic exercise. Each pair of eighths becomes one quarter chord.
% scripts/smoke_pdf.py and tests/test_smoke_pdf.py repeat these notes. Edit them together.
\header { tagline = ##f }
\paper { indent = 0 }
\score {
  \new PianoStaff <<
    \new Staff {
      \clef treble \time 4/4
      e'4 g' a' g' | f' a' g' f' | e' d' e' g' | f' e' d' e' \bar "|."
    }
    \new Staff {
      \clef bass \time 4/4
      g8[ b] g[ b] g[ b] g[ b] | f[ a] f[ a] f[ a] f[ a] |
      g[ b] g[ b] g[ b] g[ b] | f[ a] f[ a] g[ b] g[ b] |
    }
  >>
}
