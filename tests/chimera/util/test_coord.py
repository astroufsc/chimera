import os
import time

from astropy.io import ascii

from chimera.util.coord import Coord, CoordUtil


class TestCoord:
    @staticmethod
    def equal(a, b, e=0.0001):
        return abs(a - b) <= e

    def test_parsing_conversion_bsc(self):
        """Parsing and comparing to Vizier calculated values the entire 5th Bright Star Catalogue"""

        bsc = ascii.read(
            os.path.abspath(os.path.join(os.path.dirname(__file__), "bsc.dat")),
            format="tab",
            converters={},
        )

        expected_ra = []
        expected_ra_str = []

        expected_dec = []
        expected_dec_str = []

        ra = []
        dec = []

        for row in bsc:
            expected_ra.append(row[0])
            expected_dec.append(row[1])

            expected_ra_str.append(row[2].strip())
            expected_dec_str.append(row[3].strip())

            ra.append(Coord.from_hms(str(row[2])))
            dec.append(Coord.from_dms(str(row[3])))

        for i in range(len(bsc)):
            # use e=0.0001 'cause its the maximum we can get with Vizier data (4 decimal places only)

            # test conversion from HMS DMS to decimal
            assert TestCoord.equal(ra[i].deg, expected_ra[i], e=1e-4), (
                f"ra: {expected_ra[i]:.6f} != coord ra: {ra[i].deg:.6f} ({expected_ra[i] - ra[i].deg:.6f})"
            )

            assert TestCoord.equal(dec[i].deg, expected_dec[i], e=1e-4), (
                f"dec: {expected_dec[i]:.6f} != coord dec: {dec[i].deg:.64f} ({expected_dec[i] - dec[i].deg:.6f})"
            )

            # test strfcoord implementation
            assert expected_ra_str[i] == ra[i].strfcoord("%(h)02d %(m)02d %(s)04.1f"), (
                "ra: {} != coord ra: {}".format(
                    expected_ra_str[i],
                    ra[i].strfcoord("%(h)02d %(m)02d %(s)04.1f"),
                )
            )

            assert expected_dec_str[i] == dec[i].strfcoord(
                "%(d)02d %(m)02d %(s)02.0f"
            ), "dec: {} != coord dec: {}".format(
                expected_dec_str[i],
                dec[i].strfcoord("%(d)02d %(m)02d %(s)02.0f"),
            )

    def test_parsing_conversion_hipparcos(self):
        """Parsing and comparing a subset of the Hipparcos and Tycho Catalog"""

        hipp = ascii.read(
            os.path.abspath(
                os.path.join(os.path.dirname(__file__), "hipparcos-tycho.dat")
            ),
            format="tab",
        )

        expected_ra = []
        expected_ra_str = []

        expected_dec = []
        expected_dec_str = []

        ra = []
        ra_hms = []

        dec = []
        dec_dms = []

        for row in hipp:
            expected_ra_str.append(row[0].strip())
            expected_dec_str.append(row[1].strip())

            expected_ra.append(float(row[2]))
            expected_dec.append(float(row[3]))

            ra.append(Coord.from_d(str(row[2])))
            dec.append(Coord.from_d(str(row[3])))

            ra_hms.append(Coord.from_hms(str(row[0])))
            dec_dms.append(Coord.from_dms(str(row[1])))

        for i in range(len(hipp)):
            assert expected_ra_str[i] == ra_hms[i].strfcoord(
                "%(h)02d %(m)02d %(s)05.2f"
            ), "ra: {} != coord ra: {}".format(
                expected_ra_str[i],
                ra_hms[i].strfcoord("%(h)02d %(m)02d %(s)05.2f"),
            )

            assert expected_dec_str[i] == dec_dms[i].strfcoord(
                "%(d)02d %(m)02d %(s)04.1f"
            ), "dec: {} != coord dec: {}".format(
                expected_dec_str[i],
                dec_dms[i].strfcoord("%(d)02d %(m)02d %(s)04.1f"),
            )

            # test conversion from D to D
            assert TestCoord.equal(ra[i].deg, expected_ra[i], e=1e-8), (
                f"ra: {expected_ra[i]:.6f} != coord ra: {ra[i].deg:.6f} ({expected_ra[i] - ra[i].deg:.6f})"
            )

            assert TestCoord.equal(dec[i].deg, expected_dec[i], e=1e-8), (
                f"dec: {expected_dec[i]:.6f} != coord dec: {dec[i].deg:.64f} ({expected_dec[i] - dec[i].deg:.6f})"
            )

            # test conversion from DMS HMS to D
            assert TestCoord.equal(ra_hms[i].deg, expected_ra[i], e=1e-4), (
                f"ra: {expected_ra[i]:.6f} != coord ra: {ra_hms[i].deg:.6f} ({expected_ra[i] - ra_hms[i].deg:.6f})"
            )

            assert TestCoord.equal(dec_dms[i].deg, expected_dec[i], e=1e-4), (
                f"dec: {expected_dec[i]:.6f} != coord dec: {dec_dms[i].deg:.64f} ({expected_dec[i] - dec_dms[i].deg:.6f})"
            )

    def test_parse_dms(self):
        coords = []

        t_parse = 0
        t_check = 0

        for dd in range(-23, 24):
            for mm in range(0, 60):
                for ss in range(0, 60):
                    s = f"{dd:+03d}:{mm:02d}:{ss:06.3f}"

                    t = time.time()
                    c = Coord.from_dms(s)
                    t_parse += time.time() - t

                    coords.append((s, c))

        for coord in coords:
            t = time.time()
            assert coord[0] == str(coord[1]), (coord[0], "!=", str(coord[1]))
            t_check += time.time() - t

        print(
            f"#{len(coords)} coords parsed in {t_parse:.3f}s ({len(coords) / t_parse:.3f}/s) and checked in {t_check:.3f}s ({len(coords) / t_check:.3f}/s) ..."
        )


class TestHourAngle:
    """
    ra_to_ha() and ha_to_ra() answer in the conventional ranges, including
    across the 0/24 h boundary, where a bare lst - ra is ~24 h out.
    """

    def test_ra_to_ha_is_signed_around_the_meridian(self):
        for lst, ra, ha in [
            (2.0, 1.0, +1.0),  # west of the meridian
            (1.0, 2.0, -1.0),  # east of it
            (12.0, 12.0, 0.0),  # on it
            (0.5, 23.5, +1.0),  # one hour past, across the wrap
            (23.5, 0.5, -1.0),  # one hour short of it, across the wrap
        ]:
            assert TestCoord.equal(
                float(CoordUtil.ra_to_ha(Coord.from_h(ra), Coord.from_h(lst)).to_h()),
                ha,
            )

    def test_ha_to_ra_stays_on_the_clock(self):
        for lst, ha, ra in [
            (2.0, 1.0, 1.0),
            (0.5, 1.0, 23.5),  # would be -0.5 h without the wrap
            (23.5, -1.0, 0.5),
        ]:
            assert TestCoord.equal(
                float(CoordUtil.ha_to_ra(Coord.from_h(ha), Coord.from_h(lst)).to_h()),
                ra,
            )

    def test_strfcoord_carries_a_rounded_up_second_or_minute(self):
        for d, dms in [
            (79.9999999, "+80:00:00.000"),
            (29.99999999, "+30:00:00.000"),
            (-26.5666666, "-26:34:00.000"),
            (-26.55555555, "-26:33:20.000"),
            (13 + 23 / 60 + 46 / 3600, "+13:23:46.000"),
        ]:
            assert Coord.from_d(d).strfcoord() == dms
        assert Coord.from_h(5.3333333333).to_hms().strfcoord() == "05:20:00.000"
        assert Coord.from_d(10.0083333).strfcoord("%(d)02d %(m)02d %(s)02.0f") == (
            "+10 00 30"
        )

    def test_d_to_dms_rounds_before_splitting(self):
        assert CoordUtil.d_to_dms(-26.5666666, 3) == (-1, 26, 34, 0.0)
        assert CoordUtil.d_to_dms(13.5, 0) == (1, 13, 30, 0.0)
        assert CoordUtil.d_to_dms(1 / 3) == (1, 0, 20, 0.0)

    def test_strfcoord_seconds_without_a_precision(self):
        assert Coord.from_d(1.5).strfcoord("%(d)02d:%(m)02d:%(s)f") == "+01:30:0.000000"
