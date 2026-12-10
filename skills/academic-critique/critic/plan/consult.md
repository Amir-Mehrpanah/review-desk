# Plan critic: the brief a parent gives each child

Checks for a plan: asked of a node's decomposition before any child is planned or written. Default tag in brackets.

- `C:G-11` [BLOCKING] Does every child carry, besides its goal, a word budget, the facts it may use with their sources, and the points it must not make with the id of each point's home? Flag a missing field, a fact with no source, and an excluded point with no home. (user)
- `C:G-12` [BLOCKING] Does every child state which part of the parent's goal it carries, and would the parent's goal lose something if the child were cut? Flag a child whose goal is not drawn from the parent's, and a child that could be dropped without loss. (user)
- `C:G-15` [BLOCKING] Is every request a child made for a fact outside its list or an excluded point decided by the parent (granted and added, home moved, or refused with a reason) and recorded in the child's brief? Flag a child that widened its own brief and a request left undecided. (user)
