# Text critic: a paragraph as a whole

Checks for written text. Default tag in brackets.

- `C:P-1` [BLOCKING] Can the paragraph's point be stated in one sentence, and does every sentence serve it? Flag a sentence that serves another point. (Dunleavy; Cayley)
- `C:P-3` [BLOCKING] Is the point in the opening sentence or sentences, or in the last sentence, and not buried in the middle? Flag a buried point. (Schimel)
- `C:P-9` [BLOCKING] Reverse outline: write each sentence's job in a few words, in order. Is it one line of reasoning in which each step follows from the one before? Flag a step that comes back to an earlier one (a drawback or a use stated twice, use then mechanism then use again) and a step that does not follow from its neighbour; give the order that fixes it. (user; Cayley)
- `C:P-10` [BLOCKING] Does the paragraph describe a method, metric or result of others beyond what this text uses? Flag the part that only lectures. (user)
- `C:P-4` [TASTE] Read only the first and last sentences: do they concern the same topic and together give the paragraph's message? Flag a pair that does not. (Duke; Dunleavy)
- `C:OS-3` [TASTE] Placement: for each sentence, compared with two or three other places (another paragraph, where its object is introduced, notation, appendix, a caption, a cut), does staying here win? Flag a sentence that belongs elsewhere and name the place. (user)
- `C:P-6` [BLOCKING] List the grammatical subjects of the paragraph: do they form one family, or a chain that shifts only where the topic shifts? Flag a stray subject. (Duke; Williams)
- `C:P-7` [BLOCKING] Does each sentence's opening pick up the previous sentence's end or the paragraph's topic? Flag a jump; a constant subject is right only for listing facts about one thing. (Schimel)
- `C:P-8` [BLOCKING] Do the key terms of the topic sentence recur in the body, not replaced by synonyms? Flag a varied synonym for a key term. (Cayley; Mensh-Kording)
