import pytest
from dlab.experiment import reduce_events

def test_reduction_preserves_dependencies():
    graph = {'a': [], 'b': ['a'], 'c': [], 'd': ['c']}
    def oracle(items):
        assert all(set(graph[x]) <= set(items) for x in items)
        return 'b' in items
    result = reduce_events(graph, oracle)
    assert result.retained == ('a', 'b')
    assert result.one_minimal

def test_budget_and_invalid_baseline():
    assert not reduce_events({'a': []}, lambda _: True, budget=1).one_minimal
    with pytest.raises(ValueError):
        reduce_events({'a': []}, lambda _: False)

@pytest.mark.parametrize('graph', [{'a': ['b']}, {'a': ['a']}, {'a': ['b'], 'b': ['a']}])
def test_invalid_graph(graph):
    with pytest.raises(ValueError):
        reduce_events(graph, lambda _: True)



def test_repeated_trials_stop_on_inconsistent_candidate():
    outcomes = iter([True, True, True, False])
    result = reduce_events({'a': []}, lambda _: next(outcomes), budget=10, repeats=2)
    assert result.retained == ('a',)
    assert result.experiments == 4
    assert not result.one_minimal
    assert result.inconclusive_reason == 'inconsistent reproduction outcomes'


def test_repeats_count_toward_budget_without_starting_partial_candidate():
    observed = []
    def oracle(items):
        observed.append(items)
        return True
    result = reduce_events({'a': []}, oracle, budget=3, repeats=2)
    assert observed == [('a',), ('a',)]
    assert result.experiments == 2
    assert not result.one_minimal
    assert result.inconclusive_reason == 'experiment budget exhausted'


def test_repeated_trials_can_confirm_one_minimality():
    result = reduce_events({'a': [], 'b': []}, lambda items: 'b' in items, repeats=2)
    assert result.retained == ('b',)
    assert result.one_minimal
    assert result.experiments == 6
    assert result.inconclusive_reason is None


def test_inconsistent_baseline_cannot_report_reproduction():
    outcomes = iter([True, False])
    with pytest.raises(ValueError, match='baseline reproduction was inconsistent'):
        reduce_events({'a': []}, lambda _: next(outcomes), repeats=2)
