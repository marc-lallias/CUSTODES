viz = Visualizer(scene, off_screen=True)

viz.plot_scene(with_frustums=True, frustum_distance=800)   # custom frustum distance
viz.save("scene.png")

# Or use soft reset for faster loops
viz.soft_reset()
viz.plot_cube()
viz.save("cube_only.png")

# Reset camera view
viz.reset_camera(azimuth=45, elevation=15)


Where on the ground / at this altitude is this pixel looking?"
Very useful for GIS, mapping, or when you have a digital elevation model.

u, v = 400, 300
hit_point = camera.pixel_to_altitude(u, v, world_z=150)  # 150 meters above sea level

if hit_point is not None:
    print("This pixel sees this point at 150m altitude:", hit_point)
else:
    print("This pixel is looking away from altitude 150m")