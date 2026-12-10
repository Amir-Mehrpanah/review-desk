# Assumptions

**Assumptions must be defensible, not merely sufficient.** It is always possible to assume the theorem into existence. In machine learning, an assumption is contrived if:

- it cannot be motivated independently of the proof it enables,
- it is not satisfied by standard architectures or data distributions, or
- it would draw an objection from an ICML reviewer.

Flag such assumptions rather than quietly using them.

Anti-pattern: introducing an assumption because it makes the proof work, without assessing whether it is defensible.
