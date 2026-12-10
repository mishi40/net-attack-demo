"""ネットワーク攻撃シミュレーション(Pyodide 上の NetworkX で実行する)

app.js が起動時にこのファイルを取得して実行し、run_simulation(params_json) を呼び出す。
JS 側に依存しないため、通常の Python(NetworkX をインストールした環境)でも import して使える。
"""

import json
import random
import networkx as nx


def _load_graph(pajek_text):
    # Pajek 形式を読み込み、自己ループを除いた無向単純グラフ(ノード 0..n-1)に変換する
    Gm = nx.parse_pajek(pajek_text.splitlines())
    order = list(Gm.nodes())
    index = {v: i for i, v in enumerate(order)}
    G = nx.Graph()
    G.add_nodes_from(range(len(order)))
    G.add_edges_from((index[u], index[v]) for u, v in Gm.edges() if u != v)

    # Pajek ファイルに座標があれば利用する
    coords = []
    for v in order:
        d = Gm.nodes[v]
        try:
            coords.append((float(d["x"]), float(d["y"])))
        except (KeyError, TypeError, ValueError):
            coords = None
            break
    return G, coords


def _layout(G, coords, seed):
    n = G.number_of_nodes()
    if coords is not None and len(coords) == n:
        xs = [c[0] for c in coords]
        ys = [c[1] for c in coords]
        if max(xs) - min(xs) > 0 or max(ys) - min(ys) > 0:
            return xs, ys
    pos = nx.spring_layout(G, seed=seed)
    return (
        [float(pos[v][0]) for v in range(n)],
        [float(pos[v][1]) for v in range(n)],
    )


def _removal_order(G, strategy, rng):
    nodes = list(G.nodes())
    rng.shuffle(nodes)
    if strategy == "random":
        return nodes
    if strategy == "hd":
        # HD Attack: 初期次数の高い順に除去(再計算なし、同次数はランダム順)
        deg = dict(G.degree())
        nodes.sort(key=lambda v: deg[v], reverse=True)
        return nodes
    # rb: RB Attack。除去のたびに媒介中心性を再計算し、最大のノードを除去する。
    # 除去で値が変わるのは除去ノードが属していた成分だけなので、その成分のみ再計算する
    # (未正規化の媒介中心性は成分をまたぐ最短路を持たないため全体計算と一致する)
    H = G.copy()
    tiebreak = {v: rng.random() for v in G.nodes()}
    order = []
    bc = nx.betweenness_centrality(H, normalized=False)
    while H.number_of_nodes():
        if H.number_of_edges() == 0:
            # リンクが尽きると媒介中心性は全て 0 なので残りはランダム順で除去
            rest = list(H.nodes())
            rest.sort(key=lambda v: tiebreak[v])
            order.extend(rest)
            break
        v = max(H.nodes(), key=lambda x: (bc[x], tiebreak[x]))
        comp = nx.node_connected_component(H, v)
        H.remove_node(v)
        bc.pop(v, None)
        order.append(v)
        affected = comp - {v}
        if affected:
            bc.update(nx.betweenness_centrality(H.subgraph(affected), normalized=False))
    return order


def _curve(G, order):
    # 除去順を逆再生し union-find でノードを追加していくと、
    # 全ての除去数 k についての成分サイズが 1 回の走査でまとめて求まる
    n = G.number_of_nodes()
    adj = [[] for _ in range(n)]
    for u, v in G.edges():
        adj[u].append(v)
        adj[v].append(u)
    parent = [-1] * n
    size = [0] * n
    present = [False] * n
    cnt = {}  # 成分サイズ -> その成分数

    def find(x):
        root = x
        while parent[root] != root:
            root = parent[root]
        while parent[x] != root:
            parent[x], x = root, parent[x]
        return root

    def cnt_add(s, d):
        c = cnt.get(s, 0) + d
        if c:
            cnt[s] = c
        else:
            cnt.pop(s, None)

    S1 = [0.0] * (n + 1)
    S2 = [0.0] * (n + 1)
    for i in range(n - 1, -1, -1):
        v = order[i]
        parent[v] = v
        size[v] = 1
        present[v] = True
        cnt_add(1, 1)
        for u in adj[v]:
            if present[u]:
                ru = find(u)
                rv = find(v)
                if ru != rv:
                    if size[ru] < size[rv]:
                        ru, rv = rv, ru
                    cnt_add(size[ru], -1)
                    cnt_add(size[rv], -1)
                    parent[rv] = ru
                    size[ru] += size[rv]
                    cnt_add(size[ru], 1)
        s1 = 0
        s2 = 0
        for s in cnt:
            if s > s1:
                s2 = s1
                s1 = s
            elif s > s2:
                s2 = s
        if cnt.get(s1, 0) > 1:
            s2 = s1
        S1[i] = s1
        S2[i] = s2
    return S1, S2


def run_simulation(params_json):
    p = json.loads(params_json)
    strategy = p["strategy"]
    seed = int(p.get("seed", 1))

    G, coords = _load_graph(p["pajek"])
    n = G.number_of_nodes()
    if n < 2:
        raise ValueError("ネットワークのノード数が少なすぎます(N >= 2 が必要)")

    xs, ys = _layout(G, coords, seed)
    span = max(max(xs) - min(xs), max(ys) - min(ys)) or 1.0
    cx = (max(xs) + min(xs)) / 2.0
    cy = (max(ys) + min(ys)) / 2.0
    norm_pos = [
        [(xs[v] - cx) / span + 0.5, (ys[v] - cy) / span + 0.5]
        for v in range(n)
    ]

    # 乱数シード seed で 1 回だけ試行する
    order = _removal_order(G, strategy, random.Random(seed))
    c1, c2 = _curve(G, order)
    S1 = [c1[k] / n for k in range(n + 1)]  # S_1(q)/N
    S2 = [float(c2[k]) for k in range(n + 1)]  # S_2(q)

    # 頑健性指標 R = (1/N) * sum_{q=1/N..1} S_1(q)/N
    R = sum(S1[1:]) / n
    # 臨界値 q_c: S_2(q) が最大となる q(最大となる q が複数あるときは最小のもの)
    kc = max(range(n + 1), key=lambda k: c2[k])

    result = {
        "n": n,
        "edges": [[int(u), int(v)] for u, v in G.edges()],
        "pos": norm_pos,
        "degree": [int(G.degree(v)) for v in range(n)],
        "order": [int(v) for v in order],
        "q": [k / n for k in range(n + 1)],
        "S1": S1,
        "S2": S2,
        "R": R,
        "qc": kc / n,
        "seed": seed,
        "meta": {
            "edges": G.number_of_edges(),
            "avg_deg": 2.0 * G.number_of_edges() / n,
        },
    }
    return json.dumps(result)
