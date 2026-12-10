# Plan critic: breaking a section into subsections or paragraphs

Checks for a plan: asked of the goal-tree node and its children before anything under it is written, and of the assembled text once it exists. Default tag in brackets.

- `C:S-1` [BLOCKING] Does the section package one complete idea for which a short title can be found? Flag two ideas. (Schimel; Halmos)
- `C:S-2` [TASTE] Is the heading specific and informative, a declarative statement of the finding where the venue allows and the genre sets no heading form? Flag a bare category. (Whitesides; Mensh-Kording)
- `C:S-3` [BLOCKING] Does the planned opening give the section's question or goal and how it follows from what precedes? Flag an opening that starts on detail. (Schimel; Mensh-Kording)
- `C:S-4` [BLOCKING] Does the planned close give the answer to the opening question, as a result the next section can build on? Flag a section that never states what it established. (Schimel; Mensh-Kording)
- `C:S-5` [TASTE] Is a result planned as overview, specifics, significance? Flag numbers before the pattern or no meaning after them. (Schimel)
- `C:S-7` [BLOCKING] Does each paragraph rely only on what earlier ones established? Flag a paragraph that uses a result or term placed later. (Mensh-Kording; Halmos)
- `C:S-11` [TASTE] Is there a passage that could be deleted leaving the argument intact and easier to follow? Flag it for an appendix or a note. (Widom; Halmos)
- `C:S-12` [BLOCKING] Top-level section: is it broken into subsections before any paragraph is planned, each one step of the section's answer with its own goal, together covering the section's goal and nothing else? Flag a top-level section planned straight into paragraphs, a subsection with no goal of its own, and a gap or overlap between subsections. (user)
- `C:ST-6` [BLOCKING] Is there one informal sentence per planned paragraph? Flag a paragraph planned without its point. (Mensh-Kording; Widom)
- `C:PL-7` [BLOCKING] Does each planned paragraph's point fit one informal sentence, with a stated role in the story? Flag a paragraph with two points or no role. (Mensh-Kording)
- `C:S-13` [BLOCKING] Do two planned paragraphs share one object or one point, such as a metric introduced in one and its use given in the next? Flag them for a merge into one paragraph. (user)
- `C:P-2` [TASTE] Does each paragraph break coincide with a change of topic, point or perspective, not with length? Flag a break mid-topic or two topics in one paragraph. (Cayley; Schimel)
