# Plan critic: breaking a paragraph into sentences

Checks for a plan: asked of the goal-tree node and its children before anything under it is written, and of the assembled text once it exists. Default tag in brackets.

- `C:P-1` [BLOCKING] Can the paragraph's point be stated in one sentence, and does every planned sentence serve it? Flag a sentence with another job. (Dunleavy; Cayley)
- `C:P-3` [BLOCKING] Is the point planned for the opening sentence or sentences, or for the last sentence, and never the middle? Flag a buried point. (Schimel)
- `C:ST-7` [TASTE] Does the shape fit the job: point first when stating and developing, point last when assembling threads? Flag a mismatch. (Schimel)
- `C:N-C3` [TASTE] Does any planned sentence carry more items needing emphasis than it has stress positions? Flag it for a split. (Gopen-Swan)
- `C:OS-3` [TASTE] Placement: for each planned sentence, compared with two or three other places (another paragraph, where its object is introduced, notation, appendix, a caption, a cut), does staying here win? Flag a sentence that belongs elsewhere and name the place. (user)
