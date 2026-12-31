"""WestCoins — SkyBlock sell-order crafted-flip scanner.

Finds bazaar items whose *recipe cost* (insta-buying the materials) is far
below the price a sell order would fill at, ranked by expected throughput,
price-inflation risk and safety — not just raw margin.

Stdlib-only by design: ``python3 -m westcoins scan`` works anywhere with
Python 3.10+ and an internet connection.
"""

__version__ = "0.1.0"
