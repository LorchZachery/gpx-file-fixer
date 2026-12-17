# Test fixtures

Every fixture here is synthetic and written for this repository, except the files that start with
`real-`. Those are recordings from real devices, copied unchanged from two open-source projects so
that the readers are tested against real device output as well as our own generated files. They are
test data only and are not part of the installed skill.

| File | Source | License |
|---|---|---|
| `real-elemnt-bolt.fit` | python-fitparse, `tests/files/elemnt-bolt-no-application-id-inside-developer-data-id.fit`, commit `d88bb6997138c38d0c578aeaaf4108df0711d1f6` (https://github.com/dtcooper/python-fitparse) | MIT, below |
| `real-edge-820-bike.fit` | python-fitparse, `tests/files/garmin-edge-820-bike.fit`, same commit | MIT, below |
| `real-edge-820-bike-records.csv` | python-fitparse, `tests/files/garmin-edge-820-bike-records.csv`, same commit (reference values for the file above) | MIT, below |
| `real-friday-evening-run.gpx` | togeojson, `test/data/Friday-Evening-Run.gpx`, commit `d53a4e153be30cdfcb79b6fa28f7bffff31caff7` (https://github.com/placemark/togeojson) | BSD-2-Clause, below |

What each one covers:

- `real-elemnt-bolt.fit`: a Wahoo ELEMNT BOLT ride with developer data fields and power on 114 positioned records (power is written as a `<gpxpx:PowerInWatts>` extension).
- `real-edge-820-bike.fit` with its CSV: a Garmin Edge 820 ride. Positions, altitude and heart rate are checked record by record against the CSV.
- `real-friday-evening-run.gpx`: an Apple Watch export with two `<extensions>` blocks on each point (cadence and power). Both must survive a round trip.

## python-fitparse license (MIT)

```
MIT License

Copyright (c) 2011-2025, David Cooper <david@dtcooper.com>
Copyright (c) 2017-2025, Carey Metcalfe <carey@cmetcalfe.ca>

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## togeojson license (BSD-2-Clause)

```
Copyright (c) 2019 Tom MacWright, Mapbox All rights reserved.

Redistribution and use in source and binary forms, with or without modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice, this list of conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice, this list of conditions and the following disclaimer in the documentation and/or other materials provided with the distribution.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```
