# Text critic: order inside a sentence and between sentences

Checks for written text. Default tag in brackets.

- `C:G-8` [BLOCKING] Are the sentence's topic and stress the ones its plan names? Flag a sentence whose topic or stress moved. (design)
- `C:N-O1` [TASTE] Is the sentence about whatever appears first in it? Flag a sentence that opens on a side element. (Gopen-Swan; Williams)
- `C:N-O2` [TASTE] Is the first substantive phrase familiar from the preceding text? Flag new information in the topic position. (Gopen-Swan; Williams)
- `C:N-O3` [BLOCKING] Does the sentence open with a term or object not yet introduced? Flag it. (Gopen-Swan; Schimel)
- `C:N-O5` [TASTE] Does the reader know what the items of a list are examples of before reading them? Flag context after the list. (Duke)
- `C:N-C1` [TASTE] Is the last phrase the most important new content? Flag the stress position spent on something else. (Gopen-Swan; Schimel)
- `C:N-C2` [TASTE] Does the sentence end on something known, a citation aside or a minor qualifier? Flag it. (Gopen-Swan)
- `C:N-C3` [TASTE] Are there more pieces of new, important information than points of syntactic closure? Flag the sentence for a split. (Gopen-Swan)
- `C:N-C4` [TASTE] Is a multi-part ending announced by a flag word ("both", "two", "three")? Flag an unannounced one. (Gopen-Swan)
