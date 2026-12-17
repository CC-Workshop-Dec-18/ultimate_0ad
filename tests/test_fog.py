

def test_published_visibility_string_keys_and_no_sharing_between_enemies():
    from runner.fog import published_visibility

    raw = {"players": [{}, {"isMutualAlly": [False, True, False], "sharedLos": True},
                       {"isMutualAlly": [False, False, True], "sharedLos": True}],
           "entities": {"5": {"owner": 1}, "9": {"owner": 2}}}
    out = published_visibility({1: {9: "visible"}, 2: {}}, raw, [1, 2])
    assert out == {"1": {"9": "visible"}, "2": {}}
