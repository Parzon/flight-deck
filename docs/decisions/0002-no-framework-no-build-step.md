# 0002. Standard library on the server, plain JavaScript in the browser

Date: 2026-12-29

**Situation.** One user, about ten requests a second at most, on a machine that is often offline and will be left alone for months.

**Choice.** Python's own HTTP server with threads, and a page without a build step. Fonts are stored in the repository.

**Rejected.** FastAPI and React: faster to start, but they bring hundreds of packages that need updates for no feature this panel lacks.

**Cost.** Routing and input checks are written by hand, so they are covered by tests. If a second user ever appears, revisit this.
