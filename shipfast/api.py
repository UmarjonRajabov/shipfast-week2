"""T7: client for the ShipFast partner API (mock_api/server.py)."""
from __future__ import annotations

import datetime as dt
import time

import requests

RETRY_STATUSES = {429, 500, 502, 503, 504}


class ApiError(Exception):
    """Raised for API failures. `status` is the HTTP status code, or None for a timeout/connection error."""

    def __init__(self, status, message=""):
        super().__init__(f"API error {status}: {message}")
        self.status = status


class ApiClient:
    def __init__(self, base_url, api_key, timeout=2.0, max_retries=4, backoff=0.5, sleep=time.sleep):
        """Keep every argument. Always wait with self.sleep (never time.sleep directly): tests replace it."""
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff = backoff
        self.sleep = sleep
        self.session = requests.Session()
        self._day_cache: dict = {}      # date -> rates dict, or None if that date answered 404
        self._rates_cache: dict = {}    # requested date -> final rates dict

    def _wait_seconds(self, k, response):
        """Retry-After (seconds) wins; otherwise exponential backoff: backoff * 2**k."""
        if response is not None:
            header = response.headers.get("Retry-After")
            if header is not None:
                try:
                    return float(header)
                except ValueError:
                    pass
        return self.backoff * 2 ** k

    def get_json(self, path, params=None):
        """GET base_url + path with retries. Returns the parsed JSON body."""
        url = self.base_url + path
        headers = {"X-API-Key": self.api_key}
        last_status = None
        for k in range(self.max_retries + 1):        # 1 request + max_retries retries
            response = None
            try:
                response = self.session.get(url, params=params, headers=headers, timeout=self.timeout)
            except (requests.Timeout, requests.ConnectionError):
                last_status = None                   # retryable, no HTTP status
            else:
                last_status = response.status_code
                if last_status == 200:
                    return response.json()
                if last_status not in RETRY_STATUSES:
                    raise ApiError(last_status, f"GET {path} failed")   # 401, 404, ...: no retry
            if k < self.max_retries:
                self.sleep(self._wait_seconds(k, response))
        raise ApiError(last_status, f"GET {path} failed after {self.max_retries} retries")

    def _rates_for_exact_day(self, day: dt.date):
        """Rates published on exactly `day`, or None on 404. Each date is requested at most once."""
        if day not in self._day_cache:
            try:
                self._day_cache[day] = self.get_json("/rates", {"date": day.isoformat()})["rates"]
            except ApiError as e:
                if e.status != 404:
                    raise
                self._day_cache[day] = None
        return self._day_cache[day]

    def get_rates(self, day: dt.date) -> dict:
        """Rates for `day` (or the closest earlier day that has rates, at most 7 days back). Cached."""
        if isinstance(day, dt.datetime):
            day = day.date()
        if day in self._rates_cache:
            return self._rates_cache[day]
        for back in range(8):                        # day itself, then up to 7 days back
            rates = self._rates_for_exact_day(day - dt.timedelta(days=back))
            if rates is not None:
                self._rates_cache[day] = rates
                return rates
        raise ApiError(404, f"no rates for {day} or the 7 days before")

    def get_rate(self, day: dt.date, currency: str) -> float:
        """Units of `currency` per 1 USD on `day`. USD is always 1.0 (no request)."""
        currency = str(currency).strip().upper()
        if currency == "USD":
            return 1.0
        rates = self.get_rates(day)
        if currency not in rates:
            raise ApiError(None, f"no {currency} rate for {day}")
        return float(rates[currency])

    def get_all_customers(self) -> list:
        """Every customer, following next_page until it is null."""
        customers = []
        page = 1
        while page is not None:
            data = self.get_json("/customers", {"page": page})
            customers.extend(data.get("items", []))
            page = data.get("next_page")
        return customers
