# Examples

These examples use synthetic values and do not require a model or live source.

| File | Purpose |
| --- | --- |
| [serializer_demo.py](serializer_demo.py) | Convert NumPy and pandas values into strict JSON, with non-finite numbers represented as null |
| [thesis-watch.json](thesis-watch.json) | Sample request structure for the Thesis Watch workflow |

Run the serializer example after installing a documented Python dependency profile:

```bash
python examples/serializer_demo.py
```

Larger supported walkthroughs live in [scripts/](../scripts/README.md). See the
[Thesis Watch guide](../docs/product/thesis-watch.md) for the sample research request and
its required evidence. Keep private reports and real owner data out of this folder.
