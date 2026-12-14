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
