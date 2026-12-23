"""
Shopify API Client

Shared client for Shopify Admin API (REST and GraphQL).
Handles authentication, rate limiting, and error handling.
"""

from __future__ import annotations

import logging
import math
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin

import requests

logger = logging.getLogger(__name__)

MAX_RETRY_WAIT_SECONDS = 60.0


def retry_wait_seconds(header: str | None, fallback: float, now: datetime | None = None) -> float:
    """Seconds to wait before a retry, from a Retry-After header.

    The header is either a number of seconds ("2", "2.0") or an HTTP-date.
    A missing or unreadable header gives `fallback`. The result is never
    negative and never above MAX_RETRY_WAIT_SECONDS.
    """
    seconds = fallback
    if header is not None:
        try:
            seconds = float(header)
        except (TypeError, ValueError):
            try:
                retry_at = parsedate_to_datetime(header)
            except (TypeError, ValueError):
                retry_at = None
            if retry_at is not None:
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=timezone.utc)
                seconds = (retry_at - (now or datetime.now(timezone.utc))).total_seconds()
        if not math.isfinite(seconds):
            seconds = fallback
    return min(max(seconds, 0.0), MAX_RETRY_WAIT_SECONDS)


class ShopifyAPIClient:
    """
    Shared client for Shopify Admin API.

    Handles:
    - Authentication
    - Rate limiting (2 requests/second)
    - Error handling and retries
    - Both REST and GraphQL endpoints

    Usage:
        client = ShopifyAPIClient(shop="my-store", access_token="shpat_xxx")

        # REST request
        result = client.rest_request("GET", "products.json")

        # GraphQL request
        result = client.graphql_request(query, variables)
    """

    API_VERSION = "2025-01"
    MAX_RETRIES = 5
    RETRYABLE_STATUS_CODES = {429, 502, 503, 504}

    def __init__(self, shop: str, access_token: str):
        """
        Initialize the API client.

        Args:
            shop: Shop name (without .myshopify.com) or full domain
            access_token: Shopify Admin API access token
        """
        # Normalize shop name
        if ".myshopify.com" in shop:
            self.shop = shop.replace("https://", "").replace("http://", "").split(".myshopify.com")[0]
        else:
            self.shop = shop

        self.access_token = access_token
        self.base_url = f"https://{self.shop}.myshopify.com/admin/api/{self.API_VERSION}"
        self.graphql_url = f"{self.base_url}/graphql.json"

        self.session = requests.Session()
        self.session.headers.update({
            "X-Shopify-Access-Token": access_token,
            "Content-Type": "application/json",
        })

        # Rate limiting
        self.requests_made = 0
        self.last_request_time = 0.0
        self.min_request_interval = 0.5  # 2 req/sec

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.session.close()

    def close(self) -> None:
        self.session.close()

    def _rate_limit(self) -> None:
        """Implement rate limiting (2 requests/second max)."""
        now = time.time()
        elapsed = now - self.last_request_time

        if elapsed < self.min_request_interval:
            time.sleep(self.min_request_interval - elapsed)

        self.last_request_time = time.time()
        self.requests_made += 1

    def rest_request(
        self,
        method: str,
        endpoint: str,
        data: dict | None = None,
        timeout: int = 30
    ) -> dict | None:
        """
        Make REST API request with rate limiting and error handling.

        Args:
            method: HTTP method (GET, POST, PUT, DELETE)
            endpoint: API endpoint (e.g., "products.json")
            data: Request body for POST/PUT
            timeout: Request timeout in seconds

        Returns:
            Response JSON or None on error
        """
        url = urljoin(self.base_url + "/", endpoint)

        for attempt in range(self.MAX_RETRIES):
            self._rate_limit()

            try:
                if method == "GET":
                    response = self.session.get(url, timeout=timeout)
                elif method == "POST":
                    response = self.session.post(url, json=data, timeout=timeout)
                elif method == "PUT":
                    response = self.session.put(url, json=data, timeout=timeout)
                elif method == "DELETE":
                    response = self.session.delete(url, timeout=timeout)
                else:
                    raise ValueError(f"Unsupported method: {method}")

                # Retry on rate limiting or server errors
                if response.status_code in self.RETRYABLE_STATUS_CODES:
                    retry_after = retry_wait_seconds(response.headers.get("Retry-After"), fallback=2 ** attempt)
                    logger.warning("HTTP %d on %s, retry %d/%d in %.1fs...",
                                   response.status_code, endpoint, attempt + 1,
                                   self.MAX_RETRIES, retry_after)
                    time.sleep(retry_after)
                    continue

                # Check for errors
                if response.status_code >= 400:
                    error_msg = response.text[:200]
                    logger.error("API Error %d: %s", response.status_code, error_msg)
                    return None

                return response.json()

            except requests.exceptions.Timeout:
                logger.error("Request timeout: %s", endpoint)
                return None
            except requests.exceptions.RequestException as e:
                logger.error("Request failed: %s", e)
                return None

        logger.error("Max retries (%d) exceeded for %s %s", self.MAX_RETRIES, method, endpoint)
        return None

    def graphql_request(
        self,
        query: str,
        variables: dict | None = None,
        timeout: int = 30
    ) -> dict | None:
        """
        Make GraphQL API request with rate limiting and error handling.

        Args:
            query: GraphQL query or mutation
            variables: Query variables
            timeout: Request timeout in seconds

        Returns:
            Response data (without 'data' wrapper) or None on error
        """
        payload = {"query": query}
        if variables:
            payload["variables"] = variables

        for attempt in range(self.MAX_RETRIES):
            self._rate_limit()

            try:
                response = self.session.post(
                    self.graphql_url,
                    json=payload,
                    timeout=timeout
                )

                # Retry on rate limiting or server errors
                if response.status_code in self.RETRYABLE_STATUS_CODES:
                    retry_after = retry_wait_seconds(response.headers.get("Retry-After"), fallback=2 ** attempt)
                    logger.warning("HTTP %d on GraphQL, retry %d/%d in %.1fs...",
                                   response.status_code, attempt + 1,
                                   self.MAX_RETRIES, retry_after)
                    time.sleep(retry_after)
                    continue

                # Check for HTTP errors
                if response.status_code >= 400:
                    logger.error("API Error %d: %s", response.status_code, response.text[:200])
                    return None

                result = response.json()

                # Check for GraphQL errors
                if "errors" in result:
                    logger.error("GraphQL Errors: %s", result['errors'])
                    return None

                return result.get("data")

            except requests.exceptions.Timeout:
                logger.error("GraphQL request timeout")
                return None
            except requests.exceptions.RequestException as e:
                logger.error("Request failed: %s", e)
                return None

        logger.error("Max retries (%d) exceeded for GraphQL request", self.MAX_RETRIES)
        return None

    def paginate_rest(
        self,
        endpoint: str,
        resource_key: str,
        page_size: int = 250,
    ) -> list[dict]:
        """Paginate a REST list endpoint using since_id.

        Args:
            endpoint: Base endpoint with query params (e.g. "orders.json?status=any").
            resource_key: JSON key containing the array (e.g. "orders").
            page_size: Number of items per page (max 250).

        Returns:
            All collected items across pages.
        """
        separator = "&" if "?" in endpoint else "?"
        url = f"{endpoint}{separator}limit={page_size}"
        items: list[dict] = []

        while url:
            result = self.rest_request("GET", url)
            if not result:
                break
            page = result.get(resource_key, [])
            if not page:
                break
            items.extend(page)
            if len(page) < page_size:
                break
            last_id = page[-1]["id"]
            url = f"{endpoint}{separator}limit={page_size}&since_id={last_id}"

        return items

    def test_connection(self) -> bool:
        """
        Test API connection by fetching shop info.

        Returns:
            True if connection successful
        """
        result = self.rest_request("GET", "shop.json")
        if result and "shop" in result:
            shop_name = result["shop"].get("name", "Unknown")
            logger.info("Connected to: %s", shop_name)
            return True
        return False
