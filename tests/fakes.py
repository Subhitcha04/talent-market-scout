"""Shared offline fakes. FakeAdzuna answers the HTTP layer; nothing here touches the network."""
import httpx


def job(i, title="Data Analyst", company=None, loc="Bengaluru, Karnataka", sal=None):
    return {"id": str(i), "title": title, "company": {"display_name": company or f"Co{i}"},
            "location": {"display_name": loc, "area": ["India", "Karnataka", "Bengaluru"]}, "created": "2026-12-01T00:00:00Z",
            "description": "SQL and Python", "salary_min": sal, "salary_max": sal, "salary_is_predicted": "0",
            "redirect_url": f"https://x/{i}", "category": {"label": "IT Jobs"}}


class FakeAdzuna:
    def __init__(self, total=120, good=100):
        self.total, self.good, self.requests = total, good, []

    def __call__(self, request: httpx.Request):
        page = int(request.url.path.rsplit("/", 1)[1])
        self.requests.append((page, dict(request.url.params)))
        lo, hi = (page - 1) * 50, min(page * 50, self.total)
        rows = [job(i, "Data Analyst" if i < self.good else "Data Entry Operator") for i in range(lo, hi)]
        return httpx.Response(200, json={"count": self.total, "results": rows})