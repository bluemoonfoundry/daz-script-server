Seating
=======

Sit a figure on a chair, sofa, bench or bed by the prop's geometry, not its
bounding box (whose top is the backrest on most chairs). The figure should
already be in a sitting pose: :func:`~dazpy.seat.sit_on` turns and places it,
it does not bend its legs.

.. code-block:: python

   from dazpy import DazScene, seat

   scene = DazScene()
   result = seat.sit_on(scene, "Genesis 9", "Sofa", include_clothing=True)
   if not result.fit.passed:
       print(result.fit.pelvis_gap, result.fit.penetration, result.fit.penetrating_node)

:func:`~dazpy.seat.find_seat_surface` finds the seat from vertex heights,
:meth:`~dazpy.seat.SeatSurface.seats` splits sofas and benches into seats,
:func:`~dazpy.seat.plan_sit` plans offline and :func:`~dazpy.seat.fit_check`
measures the result. ``drape_dforce=True`` drapes the figure's dForce clothing
over the seat with an animated lift (:func:`~dazpy.seat.drape_seated`).

.. automodule:: dazpy.seat
   :members:
