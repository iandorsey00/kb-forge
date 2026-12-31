# Safety and product scope in Chat

These fixes apply to ordinary answers on both pipelines and to the optional review reader. The published adapter obtains product labels from the authorized v1 document's existing `groups.products`. No new public fields or public article selection are involved.

## Reproducing the original failures

Run `python -B -m unittest discover -s tests -p "test_chat_safety.py" -v` from the checkout. The cases use fictional manuals and local doubles. The following probes were also run against `6f7de682020ba99d1b2923c12e5f7cd7511622a2` before changing behavior.

| Fixture and prompt | Before | Current behavior |
| --- | --- | --- |
| A Kite K7 mill has a conditional smoke warning. The question is “Smoke every 3 minutes.” | Article mode treated `every3` as a product and abstained. | Both pipelines return “If smoke appears, stop using the mill. Request inspection.” with the emergency article's citation. No embedding, selection, expansion or writer call occurs. |
| “K7 smoked yesterday but smoke has cleared.” | Both routes offered the emergency instruction as current. | This report no longer activates the stop. |
| A K7 manual has an instruction mentioning K8 and a separate “Does not apply to K8.” A technician asks why K8 disconnects. | The experimental control printed a K8 heading above K7's procedure, even when the text itself began “Not for K8”. | The exclusion disqualifies the manual for this question. The original label remains intact. |

## Independent checks

* `preflight.emergency` scans authorized same-language warnings before planning or ranking. It checks the condition independently of the command, then considers product and device identity. A warning outside the pin can supersede it and retains its own attribution. A recognized unresolved hazard without a usable authorized instruction blocks routine advice. Search results and unassisted access remain documentary views.
* `applicability.scores` is shared by the article selector, legacy scope check and reader. Model aliases and explicit local product instructions can establish a match. A mere mention cannot override a conflicting metadata code. For example a title-only discrepancy with a specific “On …” instruction may supply a local section heading. It cannot relabel a product declared in metadata. These decisions never define the vector or summary cache partition.
* An explicit authorization decision or promise to perform work is withheld. The assistant has no execution or approval tool. It can quote documented prerequisites and the requirement for authorized human review. Preserve the final decision for a responsible person.
* In the reader, the full collection can veto disputed advice. Standalone values and affirmative or negative requirements are grouped by product, heading context, subject and property. Thus a second bulletin with different title but identical product metadata can expose a 5 V versus 8 V discrepancy. A value of 5000 mV agrees with 5 V. The second bulletin never becomes input to the writer.

## Limits

These checks recognize explicit language, labels and grammatical patterns. They cannot infer all aliases, translate a warning, reconstruct lost OCR, settle poorly marked variant boundaries or infer the present physical state of equipment. Statements combining exceptions, qualifications, novel units or implicit references can evade comparison. A short follow-up can be ambiguous when several devices were discussed. Generic household terms, unfamiliar symptoms and translated idioms can cause missed or spurious stops. Some blocked requests may have been answerable. Keep the original edition available, verify physical conditions independently and treat unresolved risks as requiring human review.
