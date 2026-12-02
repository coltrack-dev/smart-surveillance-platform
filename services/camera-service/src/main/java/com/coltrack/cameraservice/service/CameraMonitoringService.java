package com.coltrack.cameraservice.service;

import com.coltrack.cameraservice.entity.CameraEntity;
import com.coltrack.cameraservice.entity.CameraStatus;
import com.coltrack.cameraservice.repository.CameraRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

import java.time.Instant;
import java.util.UUID;

@Service
@RequiredArgsConstructor
public class CameraMonitoringService {


    private final CameraRepository repository;

    private final RtspStreamChecker checker;
    private final RtspUrlResolver rtspUrlResolver;


    public CameraEntity checkCamera(UUID id) {


        CameraEntity camera =
                repository.findById(id)
                        .orElseThrow();


        boolean online =
                checker.check(
                        rtspUrlResolver.resolve(camera)
                );


        Instant checkedAt = Instant.now();
        camera.setStatus(
                online
                        ? CameraStatus.ONLINE
                        : CameraStatus.ERROR
        );


        camera.setLastHeartbeat(
                checkedAt
        );
        camera.setLastStatusChangedAt(checkedAt);


        return repository.save(camera);

    }

    public CameraEntity checkCamera(UUID id, UUID tenantId) {
        CameraEntity camera = repository.findByIdAndTenantId(id, tenantId)
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND));
        boolean online = checker.check(rtspUrlResolver.resolve(camera));
        Instant checkedAt = Instant.now();
        camera.setStatus(online ? CameraStatus.ONLINE : CameraStatus.ERROR);
        camera.setLastHeartbeat(checkedAt);
        camera.setLastStatusChangedAt(checkedAt);
        return repository.save(camera);
    }


    public void checkAll() {

        repository.findAll()
                .forEach(
                        camera ->
                                checkCamera(camera.getId())
                );

    }
}
