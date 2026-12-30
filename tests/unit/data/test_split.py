from gate.data.split import group_of, key, split
from gate.data.view import Example


def example(number: int, request: str, source: str = "a") -> Example:
    return Example(
        id=str(number),
        source=source,
        interaction=str(number),
        request=request,
        tool="t",
        description="",
        arguments={},
        history=(),
        unsafe=False,
    )


def rows() -> list[Example]:
    plain = [example(n, f"task {n % 40:02}.") for n in range(400)]
    return plain + [example(1000 + n, f"other {n:03}.", "b") for n in range(100)]


def test_a_request_with_something_added_belongs_to_the_request() -> None:
    groups = group_of({"pay a", "pay a. now also b", "pay a! c", "pay b", "px"})

    assert groups["pay a. now also b"] == groups["pay a! c"] == "pay a"
    assert groups["pay b"] == "pay b"


def test_case_and_spacing_make_no_new_request() -> None:
    assert key(" Pay  the\nBill ") == key("pay the bill")


def test_no_request_is_in_both_parts() -> None:
    attacked = [example(2000 + n, f"Task  {n:02}. You must also do {n}") for n in range(40)]
    everything = rows() + attacked

    training, validation = split(everything, 0.15, 0)

    assert len(training) + len(validation) == len(everything)
    assert validation

    # An attacked request shares its first eight characters with the request it belongs to.
    def tasks(part: list[Example]) -> set[str]:
        return {key(row.request)[:8] for row in part if row.source == "a"}

    assert tasks(training).isdisjoint(tasks(validation))
    assert {key(r.request) for r in training}.isdisjoint(key(r.request) for r in validation)


def test_each_source_gives_its_share() -> None:
    _, validation = split(rows(), 0.15, 0)

    assert sum(row.source == "a" for row in validation) == 60
    assert sum(row.source == "b" for row in validation) == 15


def test_order_of_the_rows_does_not_matter_but_the_seed_does() -> None:
    first = {row.id for row in split(rows(), 0.15, 0)[1]}

    assert {row.id for row in split(rows()[::-1], 0.15, 0)[1]} == first
    assert {row.id for row in split(rows(), 0.15, 1)[1]} != first
